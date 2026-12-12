"""升级 / 恢复演练（红线：升级后金额不变、.bak 可还原）。

背景
----
``test_billing_safety.py`` 已覆盖：
  - V2 → 当前版本升级后金额字段保留（``test_v2_migration_preserves_money``）
  - 升级前生成不冲突的 sqlite ``.bak``（``test_schema_upgrade_creates_unique_sqlite_backup``）

本脚本不重复上述断言，专注说明书中的「关程序 → 用备份替换 rent.db」恢复路径：
  1. 构造真实 V2 schema 旧库（含已知金额）
  2. 走 ``init_db`` 升级到当前 schema
  3. 确认升级后金额不变，且生成了 ``.bak``
  4. 校验 ``.bak`` 仍是 V2、金额与升级前指纹一致
  5. 用 ``.bak`` 覆盖 ``rent.db`` 模拟人工恢复，再二次升级，金额仍一致

运行：python3 test_upgrade_restore_drill.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import traceback
import unittest

import database as db

# 升级前写入的金额指纹（故意用非整十，便于发现静默改写）
_ROOM_NO = "DRILL-V2"
_TENANT = "演练租客"
_MONTHLY_RENT = 1688.5
_WATER_FEE = 17.75
_ELECTRIC_FEE = 42.3
_OTHER_FEE = 50.0
_TOTAL_AMOUNT = 1798.55
_BILL_MONTH = "2026-03"


_V2_SCHEMA = """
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
    status TEXT NOT NULL DEFAULT '在租',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE meter_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    record_date TEXT NOT NULL,
    water_reading REAL NOT NULL DEFAULT 0,
    electric_reading REAL NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT ''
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
    status TEXT NOT NULL DEFAULT '未收',
    paid_date TEXT NOT NULL DEFAULT '',
    reading_date TEXT NOT NULL DEFAULT '',
    prev_water_reading REAL,
    prev_electric_reading REAL,
    current_water_reading REAL,
    current_electric_reading REAL,
    UNIQUE (room_id, bill_month)
);
PRAGMA user_version = 2;
"""


def _money_fingerprint(conn: sqlite3.Connection) -> dict[str, float | str | int]:
    """从原始 sqlite 连接读取金额指纹（不经 ORM，避免升级逻辑干扰）。"""
    room = conn.execute(
        "SELECT room_no, tenant_name, monthly_rent FROM rooms WHERE room_no = ?",
        (_ROOM_NO,),
    ).fetchone()
    bill = conn.execute(
        """
        SELECT bill_month, rent_amount, water_fee, electric_fee,
               other_fee, total_amount, status
        FROM bills WHERE room_id = 1 AND bill_month = ?
        """,
        (_BILL_MONTH,),
    ).fetchone()
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if room is None or bill is None:
        raise AssertionError("演练库缺少预期房源或账单行")
    return {
        "version": int(version),
        "room_no": room[0],
        "tenant_name": room[1],
        "monthly_rent": float(room[2]),
        "bill_month": bill[0],
        "rent_amount": float(bill[1]),
        "water_fee": float(bill[2]),
        "electric_fee": float(bill[3]),
        "other_fee": float(bill[4]),
        "total_amount": float(bill[5]),
        "status": bill[6],
    }


def _assert_expected_money(
    case: unittest.TestCase, fingerprint: dict[str, float | str | int]
) -> None:
    case.assertEqual(fingerprint["room_no"], _ROOM_NO)
    case.assertEqual(fingerprint["tenant_name"], _TENANT)
    case.assertAlmostEqual(float(fingerprint["monthly_rent"]), _MONTHLY_RENT, places=2)
    case.assertEqual(fingerprint["bill_month"], _BILL_MONTH)
    case.assertAlmostEqual(float(fingerprint["rent_amount"]), _MONTHLY_RENT, places=2)
    case.assertAlmostEqual(float(fingerprint["water_fee"]), _WATER_FEE, places=2)
    case.assertAlmostEqual(float(fingerprint["electric_fee"]), _ELECTRIC_FEE, places=2)
    case.assertAlmostEqual(float(fingerprint["other_fee"]), _OTHER_FEE, places=2)
    case.assertAlmostEqual(float(fingerprint["total_amount"]), _TOTAL_AMOUNT, places=2)
    case.assertEqual(fingerprint["status"], "未收")


def _build_v2_db(path: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(_V2_SCHEMA)
        conn.execute(
            """
            INSERT INTO rooms (
                room_no, tenant_name, monthly_rent, water_price,
                electric_price, fixed_fee, status
            ) VALUES (?, ?, ?, 5, 1, 50, '在租')
            """,
            (_ROOM_NO, _TENANT, _MONTHLY_RENT),
        )
        conn.execute(
            """
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee,
                electric_fee, other_fee, total_amount, due_date, status
            ) VALUES (1, ?, ?, ?, ?, ?, ?, '2026-03-05', '未收')
            """,
            (
                _BILL_MONTH,
                _MONTHLY_RENT,
                _WATER_FEE,
                _ELECTRIC_FEE,
                _OTHER_FEE,
                _TOTAL_AMOUNT,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _find_upgrade_backups(directory: str) -> list[str]:
    return sorted(
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if f"pre-v{db._SCHEMA_VERSION}-from-v2" in name and ".bak" in name
    )


class UpgradeRestoreDrillTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_upgrade_drill_")
        self._original_db = db.DB_PATH
        self._db_path = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.DB_PATH = self._db_path

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db
        self._tmpdir.cleanup()

    def test_upgrade_bak_and_manual_restore_roundtrip(self) -> None:
        _build_v2_db(self._db_path)

        before = sqlite3.connect(self._db_path)
        try:
            fingerprint_before = _money_fingerprint(before)
        finally:
            before.close()
        self.assertEqual(fingerprint_before["version"], 2)
        _assert_expected_money(self, fingerprint_before)

        # 升级到当前版本（应自动生成 .bak）
        db.init_db()

        after = sqlite3.connect(self._db_path)
        try:
            fingerprint_after = _money_fingerprint(after)
        finally:
            after.close()
        self.assertEqual(fingerprint_after["version"], db._SCHEMA_VERSION)
        _assert_expected_money(self, fingerprint_after)

        backups = _find_upgrade_backups(self._tmpdir.name)
        self.assertTrue(
            backups,
            f"升级后应生成 .pre-v{db._SCHEMA_VERSION}-from-v2-*.bak",
        )
        bak_path = backups[-1]
        self.assertTrue(os.path.isfile(bak_path))
        self.assertGreater(os.path.getsize(bak_path), 0)

        bak_conn = sqlite3.connect(bak_path)
        try:
            fingerprint_bak = _money_fingerprint(bak_conn)
        finally:
            bak_conn.close()
        self.assertEqual(fingerprint_bak["version"], 2)
        _assert_expected_money(self, fingerprint_bak)

        # 模拟人工恢复：关程序后用 .bak 覆盖 rent.db
        shutil.copy2(bak_path, self._db_path)
        restored = sqlite3.connect(self._db_path)
        try:
            fingerprint_restored = _money_fingerprint(restored)
        finally:
            restored.close()
        self.assertEqual(fingerprint_restored["version"], 2)
        _assert_expected_money(self, fingerprint_restored)

        # 恢复后再打开程序会再次升级；金额仍须保持
        db.init_db()
        reupgraded = sqlite3.connect(self._db_path)
        try:
            fingerprint_reupgraded = _money_fingerprint(reupgraded)
        finally:
            reupgraded.close()
        self.assertEqual(fingerprint_reupgraded["version"], db._SCHEMA_VERSION)
        _assert_expected_money(self, fingerprint_reupgraded)

        # ORM 路径也读得到同一笔金额
        bill = db.get_bill(1) or {}
        room = db.get_room(1) or {}
        self.assertAlmostEqual(float(bill["total_amount"]), _TOTAL_AMOUNT, places=2)
        self.assertAlmostEqual(float(bill["rent_amount"]), _MONTHLY_RENT, places=2)
        self.assertAlmostEqual(float(room["monthly_rent"]), _MONTHLY_RENT, places=2)


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        UpgradeRestoreDrillTests
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    print(f"\n升级/恢复演练全部通过：{result.testsRun} 项")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
