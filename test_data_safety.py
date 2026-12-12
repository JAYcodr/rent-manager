"""数据安全红线测试：单实例锁、版本过新、完整性、崩溃恢复、.bak 提示。

只依赖标准库与本目录 database。子进程 + 强杀覆盖 Linux / Windows。
运行：python test_data_safety.py
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import traceback
import unittest

import database as db

# 子进程脚本：在指定崩溃点打印 READY 后睡眠，等待父进程强杀。
_CRASH_CHILD = textwrap.dedent(
    r"""
    import datetime as dt
    import os
    import sys
    import time

    import database as db

    db_path = sys.argv[1]
    mode = sys.argv[2]
    point = sys.argv[3]
    room_no = sys.argv[4] if len(sys.argv) > 4 else "CRASH"
    db.DB_PATH = db_path
    today = dt.date.today().isoformat()

    def hook(name: str) -> None:
        if name != point:
            return
        print("READY", flush=True)
        time.sleep(120)

    db._CRASH_HOOK = hook

    if mode == "bill":
        db.init_db()
        room_id = db.add_room(
            room_no,
            monthly_rent=1500,
            water_price=5,
            electric_price=1,
            next_pay_date="2026-12-15",
        )
        print(f"ROOM_ID={room_id}", flush=True)
        db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-12",
            rent_amount=1500,
            water_usage=10,
            water_fee=50,
            electric_usage=20,
            electric_fee=20,
            total_amount=1570,
            due_date="2026-12-15",
            reading_date=today,
            prev_water_reading=100,
            current_water_reading=110,
            prev_electric_reading=200,
            current_electric_reading=220,
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
            rent_calc_note="满1个月",
            save_meter_reading=True,
            meter_notes="崩溃演练抄表",
        )
    elif mode == "paid":
        db.init_db()
        room_id = db.add_room(
            room_no,
            monthly_rent=1800,
            next_pay_date="2026-12-15",
        )
        bill_id = db.add_bill(
            room_id,
            "2026-12",
            rent_amount=1800,
            total_amount=1800,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        print(f"BILL_ID={bill_id}", flush=True)
        db.mark_bill_paid(bill_id, "2026-12-12")
    elif mode == "migrate":
        # 库已是 V2；init_db 会升级，在重建抄表表中途注入崩溃点。
        db.init_db()
    else:
        raise SystemExit(f"unknown mode: {mode}")
    """
)

_V2_SEED_SQL = """
PRAGMA user_version = 2;
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_no TEXT NOT NULL UNIQUE,
    tenant_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    monthly_rent REAL NOT NULL DEFAULT 0,
    deposit REAL NOT NULL DEFAULT 0,
    water_price REAL NOT NULL DEFAULT 0,
    electric_price REAL NOT NULL DEFAULT 0,
    fixed_fee REAL NOT NULL DEFAULT 0,
    start_date TEXT NOT NULL DEFAULT '',
    end_date TEXT NOT NULL DEFAULT '',
    next_pay_date TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '在租'
        CHECK (status IN ('在租', '空置')),
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE meter_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    record_date TEXT NOT NULL,
    water_reading REAL NOT NULL DEFAULT 0,
    electric_reading REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
);
CREATE TABLE bills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    bill_month TEXT NOT NULL,
    rent_amount REAL NOT NULL DEFAULT 0,
    water_usage REAL NOT NULL DEFAULT 0,
    water_fee REAL NOT NULL DEFAULT 0,
    electric_usage REAL NOT NULL DEFAULT 0,
    electric_fee REAL NOT NULL DEFAULT 0,
    other_fee REAL NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    due_date TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '未收'
        CHECK (status IN ('未收', '已收')),
    paid_date TEXT NOT NULL DEFAULT '',
    reading_date TEXT NOT NULL DEFAULT '',
    prev_water_reading REAL,
    prev_electric_reading REAL,
    current_water_reading REAL,
    current_electric_reading REAL,
    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE,
    UNIQUE (room_id, bill_month)
);
INSERT INTO rooms (
    room_no, tenant_name, monthly_rent, water_price, electric_price,
    next_pay_date, status
) VALUES ('MIG-1', '迁移崩溃', 2000, 3.5, 1.2, '2026-12-15', '在租');
INSERT INTO meter_readings (
    room_id, record_date, water_reading, electric_reading, notes
) VALUES (1, '2026-11-01', 80, 900, '底数');
INSERT INTO bills (
    room_id, bill_month, rent_amount, water_fee, electric_fee,
    total_amount, due_date, status
) VALUES (1, '2026-11', 2000, 35, 24, 2059, '2026-11-15', '未收');
"""


def _force_kill(proc: subprocess.Popen[str]) -> None:
    """跨平台强杀子进程（不等待其清理事务）。"""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.kill()
        else:
            os.kill(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=15)


def _run_crash_child(
    db_path: str,
    mode: str,
    point: str,
    *,
    room_no: str = "CRASH",
    ready_token: str = "READY",
    timeout: float = 30.0,
) -> str:
    """启动子进程，等到 ready_token 后强杀，返回已捕获的 stdout。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, "-c", _CRASH_CHILD, db_path, mode, point, room_no],
        cwd=os.path.dirname(os.path.abspath(db.__file__)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    deadline = time.time() + timeout
    buffered = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            err = proc.stderr.read() if proc.stderr else ""
            raise AssertionError(
                f"子进程在发出 {ready_token} 前退出 "
                f"code={proc.returncode} stdout={buffered!r} stderr={err!r}"
            )
        line = proc.stdout.readline()
        if line:
            buffered += line
            if ready_token in line:
                break
        else:
            time.sleep(0.05)
    else:
        _force_kill(proc)
        err = proc.stderr.read() if proc.stderr else ""
        raise TimeoutError(
            f"等待 {ready_token} 超时 stdout={buffered!r} stderr={err!r}"
        )

    _force_kill(proc)
    # 排空管道，避免 Windows 上管道阻塞残留。
    try:
        more_out, more_err = proc.communicate(timeout=5)
        buffered += more_out or ""
        _ = more_err
    except subprocess.TimeoutExpired:
        pass
    return buffered


class DataSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_data_safety_",
            ignore_cleanup_errors=True,
        )
        self._original_db = db.DB_PATH
        self._original_hook = db._CRASH_HOOK
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db._CRASH_HOOK = None

    def tearDown(self) -> None:
        db._CRASH_HOOK = self._original_hook
        db.DB_PATH = self._original_db
        self._tmpdir.cleanup()

    def test_schema_too_new_rejected_without_rewrite(self) -> None:
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        conn.executescript(db._SCHEMA_SQL)
        future = db._SCHEMA_VERSION + 7
        conn.execute(f"PRAGMA user_version = {future}")
        conn.commit()
        conn.close()

        with self.assertRaises(db.SchemaTooNewError):
            db.init_db()

        verify = sqlite3.connect(path)
        version = int(verify.execute("PRAGMA user_version").fetchone()[0])
        verify.close()
        self.assertEqual(version, future)

    def test_quick_check_failure_points_to_bak_no_overwrite(self) -> None:
        db.init_db()
        # 制造一个合法 .bak，再破坏主库文件头。
        bak = db.DB_PATH + ".manual-test.bak"
        with open(db.DB_PATH, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
        with open(db.DB_PATH, "wb") as handle:
            handle.write(b"NOT_A_SQLITE_DATABASE_CORRUPT")

        with self.assertRaises(db.DatabaseIntegrityError) as ctx:
            db.init_db()
        message = str(ctx.exception)
        self.assertIn(".bak", message)
        self.assertIn(os.path.basename(bak), message)
        # 原库未被自动替换
        with open(db.DB_PATH, "rb") as handle:
            self.assertTrue(handle.read().startswith(b"NOT_A_SQLITE"))

    def test_instance_lock_blocks_second_and_survives_stale_file(self) -> None:
        lock_path = db._lock_path_for_db(db.DB_PATH)
        # 模拟崩溃残留的锁文件（无 OS 锁持有者）
        with open(lock_path, "w", encoding="utf-8") as handle:
            handle.write("99999999\n")

        first = db.acquire_instance_lock(db.DB_PATH)
        self.assertTrue(first.acquired)
        with self.assertRaises(db.InstanceLockError):
            db.acquire_instance_lock(db.DB_PATH)
        first.release()

        # 释放后即使文件曾残留，也应能再次获取
        second = db.acquire_instance_lock(db.DB_PATH)
        self.assertTrue(second.acquired)
        second.release()

    def test_instance_lock_io_failure_raises_instance_lock_error(self) -> None:
        """数据目录不可写时应抛 InstanceLockError，而不是裸 PermissionError。"""
        lock_path = db._lock_path_for_db(db.DB_PATH)
        # 用同名目录占位：open(path, "a+b") 在 Windows / POSIX 上都会抛 OSError
        os.makedirs(lock_path)
        try:
            with self.assertRaises(db.InstanceLockError) as ctx:
                db.acquire_instance_lock(db.DB_PATH)
            message = str(ctx.exception)
            self.assertIn("锁文件", message)
            self.assertIn(lock_path, message)
        finally:
            os.rmdir(lock_path)

        # 障碍清除后应恢复正常获取
        lock = db.acquire_instance_lock(db.DB_PATH)
        self.assertTrue(lock.acquired)
        lock.release()

    def test_find_recent_backups_orders_newest_first(self) -> None:
        db.init_db()
        older = db.DB_PATH + ".pre-v4-from-v2-old.bak"
        newer = db.DB_PATH + ".pre-v4-from-v2-new.bak"
        with open(older, "wb") as handle:
            handle.write(b"old")
        time.sleep(0.05)
        with open(newer, "wb") as handle:
            handle.write(b"new")
        found = db.find_recent_backups(db.DB_PATH, limit=2)
        self.assertGreaterEqual(len(found), 2)
        self.assertEqual(found[0], newer)

    def test_crash_during_create_bill_rolls_back(self) -> None:
        db.init_db()

        for index, point in enumerate(
            ("after_meter_before_bill", "after_bill_before_commit")
        ):
            with self.subTest(point=point):
                room_no = f"CRASH-BILL-{index}"
                out = _run_crash_child(
                    db.DB_PATH, "bill", point, room_no=room_no
                )
                self.assertIn("ROOM_ID=", out)
                room_id = int(
                    next(
                        line.split("=", 1)[1]
                        for line in out.splitlines()
                        if line.startswith("ROOM_ID=")
                    )
                )
                db.init_db()
                with db.get_connection() as conn:
                    ok, detail = db._quick_check_ok(conn)
                    self.assertTrue(ok, detail)
                    bills = conn.execute(
                        "SELECT COUNT(*) FROM bills WHERE room_id = ?",
                        (room_id,),
                    ).fetchone()[0]
                    readings = conn.execute(
                        "SELECT COUNT(*) FROM meter_readings WHERE room_id = ?",
                        (room_id,),
                    ).fetchone()[0]
                # 房源在出账前提交，可保留；半截账单/抄表必须回滚。
                self.assertIsNotNone(db.get_room(room_id))
                self.assertEqual(bills, 0)
                self.assertEqual(readings, 0)

    def test_crash_during_mark_paid_keeps_amount_and_unpaid(self) -> None:
        db.init_db()
        room_id = db.add_room(
            "PAID-BASE",
            monthly_rent=1800,
            next_pay_date="2026-12-15",
        )
        bill_id = db.add_bill(
            room_id,
            "2026-11",
            rent_amount=1800,
            total_amount=1800,
            due_date="2026-11-15",
            rent_start_date="2026-11-15",
            rent_end_date="2026-12-14",
        )
        # 子进程自建账单并在标记已收提交前崩溃
        out = _run_crash_child(
            db.DB_PATH,
            "paid",
            "after_mark_paid_before_commit",
            room_no="CRASH-PAID",
        )
        self.assertIn("BILL_ID=", out)
        child_bill_id = int(
            next(
                line.split("=", 1)[1]
                for line in out.splitlines()
                if line.startswith("BILL_ID=")
            )
        )

        db.init_db()
        with db.get_connection() as conn:
            ok, detail = db._quick_check_ok(conn)
            self.assertTrue(ok, detail)

        # 基线账单金额不变
        base = db.get_bill(bill_id) or {}
        self.assertEqual(base.get("total_amount"), 1800.0)
        self.assertEqual(base.get("status"), db.BILL_STATUS_UNPAID)

        crashed = db.get_bill(child_bill_id) or {}
        self.assertEqual(crashed.get("total_amount"), 1800.0)
        self.assertEqual(crashed.get("status"), db.BILL_STATUS_UNPAID)
        self.assertEqual(crashed.get("paid_date") or "", "")

    def test_crash_during_migration_restarts_safely(self) -> None:
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        conn.executescript(_V2_SEED_SQL)
        conn.commit()
        conn.close()

        fingerprint = (2000.0, 35.0, 24.0, 2059.0)
        _run_crash_child(
            path, "migrate", "before_meter_rebuild_swap", timeout=45.0
        )

        # 重启应能继续升级或安全回退到可用状态；金额指纹不变。
        db.init_db()
        with db.get_connection() as conn:
            ok, detail = db._quick_check_ok(conn)
            self.assertTrue(ok, detail)
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            row = conn.execute(
                """
                SELECT rent_amount, water_fee, electric_fee, total_amount
                FROM bills WHERE bill_month = '2026-11'
                """
            ).fetchone()
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIsNotNone(row)
        self.assertEqual(
            tuple(float(row[i]) for i in range(4)),
            fingerprint,
        )
        backups = db.find_recent_backups(path)
        self.assertTrue(backups, "迁移前应留下 .bak 供人工恢复")

    def test_crash_after_meter_drop_recovers_on_restart(self) -> None:
        """DROP 主表后、RENAME 前被杀：重启须能扶正或续跑，金额不变。"""
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        conn.executescript(_V2_SEED_SQL)
        conn.commit()
        conn.close()

        fingerprint = (2000.0, 35.0, 24.0, 2059.0)
        _run_crash_child(
            path, "migrate", "after_meter_rebuild_drop", timeout=45.0
        )
        db.init_db()
        with db.get_connection() as conn:
            ok, detail = db._quick_check_ok(conn)
            self.assertTrue(ok, detail)
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            row = conn.execute(
                """
                SELECT rent_amount, water_fee, electric_fee, total_amount
                FROM bills WHERE bill_month = '2026-11'
                """
            ).fetchone()
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIn("meter_readings", tables)
        self.assertNotIn("_meter_readings_v4", tables)
        self.assertEqual(
            tuple(float(row[i]) for i in range(4)),
            fingerprint,
        )


def main() -> int:
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(DataSafetyTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    except Exception:
        traceback.print_exc()
        return 1
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
