"""金额、租金周期、收款提醒与重叠校验的红线级自动化测试。

只依赖标准库与本目录 database/notifier，不启动 GUI。
运行：python3 test_billing_safety.py
"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import tempfile
import traceback
import unittest
from decimal import Decimal

import database as db
import notifier


class BillingSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_safety_")
        self._original_db = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db
        self._tmpdir.cleanup()

    def test_period_rent_month_end_and_leap_year(self) -> None:
        cases = (
            (1200, "2026-01-31", "2026-02-28", 1200.0, 1, 0),
            (1200, "2024-01-31", "2024-02-29", 1200.0, 1, 0),
            (1200, "2026-04-30", "2026-05-29", 1200.0, 1, 0),
            (1800, "2025-12-15", "2026-01-14", 1800.0, 1, 0),
            (1200, "2026-12-01", "2026-12-15", 600.0, 0, 15),
        )
        for rent, start, end, amount, months, extra in cases:
            with self.subTest(start=start, end=end):
                result = db.calculate_period_rent(rent, start, end)
                self.assertEqual(result["full_months"], months)
                self.assertEqual(result["extra_days"], extra)
                self.assertAlmostEqual(result["rent_amount"], amount, places=2)

    def test_period_rent_rejects_reversed_range(self) -> None:
        with self.assertRaises(ValueError):
            db.calculate_period_rent(1000, "2026-02-01", "2026-01-01")

    def test_align_pay_day_across_months(self) -> None:
        self.assertEqual(db.align_pay_day_to_month("2026-12", 15), "2026-12-15")
        self.assertEqual(db.align_pay_day_to_month("2027-01", 15), "2027-01-15")
        self.assertEqual(
            db.default_rent_period_for_pay_day("2026-12", 15),
            ("2026-12-15", "2027-01-14"),
        )
        self.assertEqual(
            db.default_rent_period_for_pay_day("2027-01", 15),
            ("2027-01-15", "2027-02-14"),
        )
        # 改月份后周期不得与上月相同
        self.assertNotEqual(
            db.default_rent_period_for_pay_day("2026-12", 15),
            db.default_rent_period_for_pay_day("2027-01", 15),
        )

    def test_fee_total_and_zero_amount_bill(self) -> None:
        room_id = db.add_room("Z-1", monthly_rent=0, next_pay_date="2026-12-15")
        bill_id = db.add_bill(
            room_id,
            "2026-12",
            rent_amount=0,
            water_fee=0,
            electric_fee=0,
            other_fee=0,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        bill = db.get_bill(bill_id) or {}
        self.assertAlmostEqual(bill["total_amount"], 0.0, places=2)

    def test_duplicate_month_and_overlapping_period_blocked(self) -> None:
        room_id = db.add_room("Z-2", monthly_rent=1000, next_pay_date="2026-12-15")
        db.add_bill(
            room_id,
            "2026-12",
            rent_amount=1000,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        with self.assertRaises(ValueError):
            db.add_bill(room_id, "2026-12", rent_amount=1000)
        with self.assertRaises(ValueError):
            db.add_bill(
                room_id,
                "2027-01",
                rent_amount=1000,
                due_date="2027-01-10",
                rent_start_date="2027-01-01",
                rent_end_date="2027-01-31",
            )
        # 紧挨着的下一周期应允许
        ok_id = db.add_bill(
            room_id,
            "2027-01",
            rent_amount=1000,
            due_date="2027-01-15",
            rent_start_date="2027-01-15",
            rent_end_date="2027-02-14",
        )
        self.assertGreater(ok_id, 0)

    def test_due_soon_bill_not_missed_after_next_pay_advance(self) -> None:
        today = dt.date(2026, 12, 12)
        room_id = db.add_room(
            "Z-3",
            monthly_rent=600,
            next_pay_date="2027-01-15",
            status=db.ROOM_STATUS_RENTED,
        )
        unpaid = db.add_bill(
            room_id,
            "2026-12",
            rent_amount=600,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        db.add_bill(
            room_id,
            "2027-01",
            rent_amount=600,
            due_date="2027-01-15",
            status=db.BILL_STATUS_PAID,
            paid_date="2026-12-12",
            rent_start_date="2027-01-15",
            rent_end_date="2027-02-14",
        )
        warnings = db.get_startup_warnings(today=today, pay_days=7)
        self.assertEqual(warnings["overdue_bills"], [])
        self.assertEqual(warnings["upcoming_pay_rooms"], [])
        self.assertEqual(len(warnings["due_soon_bills"]), 1)
        self.assertEqual(warnings["due_soon_bills"][0]["id"], unpaid)
        self.assertEqual(warnings["due_soon_bills"][0]["days_left"], 3)

        subject, body, total = notifier.build_warning_message(warnings)
        self.assertIn("待办提醒", subject)
        self.assertGreaterEqual(total, 1)
        self.assertIn("2026-12-15", body)
        self.assertIn("600", body)

    def test_meter_reading_rejects_all_empty_and_allows_partial(self) -> None:
        room_id = db.add_room("Z-4", monthly_rent=800)
        with self.assertRaises(ValueError):
            db.add_meter_reading(room_id, "2026-12-01")
        reading_id = db.add_meter_reading(
            room_id,
            "2026-12-01",
            water_reading=None,
            electric_reading=10,
            hot_water_reading=None,
        )
        latest = db.get_latest_utility_readings(room_id)
        self.assertIsNone(latest["water"])
        self.assertIsNone(latest["hot_water"])
        self.assertEqual(latest["electric"]["reading"], 10.0)
        self.assertGreater(reading_id, 0)

    def test_create_bill_with_reading_is_atomic(self) -> None:
        room_id = db.add_room("Z-5", monthly_rent=1000, next_pay_date="2026-12-15")
        today = dt.date.today().isoformat()
        reading_id, bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-12",
            rent_amount=1000,
            due_date="2026-12-15",
            reading_date=today,
            current_water_reading=12,
            current_electric_reading=100,
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
            save_meter_reading=True,
        )
        self.assertIsNotNone(reading_id)
        self.assertGreater(bill_id, 0)
        self.assertEqual(
            (db.get_meter_reading(reading_id) or {})["record_date"],
            today,
        )

        # 同月重复出账应整笔失败，且不能残留第二笔抄表。
        before = len(db.list_meter_readings(room_id))
        with self.assertRaises(ValueError):
            db.create_bill_with_optional_reading(
                room_id=room_id,
                bill_month="2026-12",
                rent_amount=1000,
                due_date="2026-12-15",
                reading_date=today,
                current_water_reading=20,
                rent_start_date="2026-12-15",
                rent_end_date="2027-01-14",
                save_meter_reading=True,
            )
        self.assertEqual(len(db.list_meter_readings(room_id)), before)

    def test_future_meter_date_poisons_latest_and_overcharges(self) -> None:
        """红线：未来抄表日写入已被拒绝，不再污染最新底数。"""
        room_id = db.add_room(
            "Z-FUT",
            monthly_rent=1000,
            water_price=5,
            electric_price=1,
        )
        with self.assertRaises(ValueError):
            db.add_meter_reading(
                room_id,
                "2099-01-14",
                water_reading=110,
                notes="错误的未来抄表日",
            )
        with self.assertRaises(ValueError):
            db.create_bill_with_optional_reading(
                room_id=room_id,
                bill_month="2026-12",
                rent_amount=1000,
                due_date="2026-12-15",
                reading_date="2099-01-14",
                current_water_reading=110,
                rent_start_date="2026-12-15",
                rent_end_date="2099-01-14",
                save_meter_reading=True,
            )
        self.assertEqual(db.list_meter_readings(room_id), [])

    def test_same_day_readings_use_later_id_as_latest(self) -> None:
        """正确方案：抄表日用当天；同日多期靠更大 id 作为最新底数。"""
        room_id = db.add_room("Z-SAME", monthly_rent=1000)
        today = dt.date.today().isoformat()
        first = db.add_meter_reading(
            room_id,
            today,
            water_reading=110,
            notes="抄表出账（结算至 2027-01-14）",
        )
        second = db.add_meter_reading(
            room_id,
            today,
            water_reading=125,
            notes="抄表出账（结算至 2027-02-14）",
        )
        self.assertGreater(second, first)
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 125.0)
        self.assertEqual(latest["water"]["record_date"], today)
        current = 130.0
        usage = round(current - float(latest["water"]["reading"]), 2)
        self.assertAlmostEqual(usage, 5.0, places=2)

    def test_schema_upgrade_creates_unique_sqlite_backup(self) -> None:
        path = db.DB_PATH
        conn = __import__("sqlite3").connect(path)
        try:
            conn.execute(
                "INSERT INTO rooms (room_no, monthly_rent) VALUES ('BAK', 1)"
            )
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        finally:
            conn.close()
        first = db._backup_db_before_upgrade(path, 2)
        second = db._backup_db_before_upgrade(path, 2)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertNotEqual(first, second)
        self.assertTrue(os.path.isfile(first or ""))
        self.assertTrue(os.path.isfile(second or ""))
        # backup API 备份应能读到业务表
        check = __import__("sqlite3").connect(first or "")
        try:
            row = check.execute(
                "SELECT room_no FROM rooms WHERE room_no = 'BAK'"
            ).fetchone()
            self.assertIsNotNone(row)
        finally:
            check.close()
        db.init_db()
        backups = [
            name
            for name in os.listdir(self._tmpdir.name)
            if f"pre-v{db._SCHEMA_VERSION}-from-v2" in name and ".bak" in name
        ]
        self.assertTrue(backups, "升级前应生成 .bak 备份文件")

    def test_v2_migration_preserves_money(self) -> None:
        """升级不得改动旧账单金额（红线：迁移后可恢复）。"""
        path = db.DB_PATH
        conn = __import__("sqlite3").connect(path)
        try:
            conn.executescript(
                """
                DROP TABLE IF EXISTS bills;
                DROP TABLE IF EXISTS meter_readings;
                DROP TABLE IF EXISTS rooms;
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
                INSERT INTO rooms (
                    room_no, tenant_name, monthly_rent, water_price,
                    electric_price, fixed_fee, status
                ) VALUES ('MIG-1', '旧客', 1500, 5, 1, 50, '在租');
                INSERT INTO bills (
                    room_id, bill_month, rent_amount, water_fee,
                    electric_fee, other_fee, total_amount, due_date, status
                ) VALUES (1, '2026-01', 1500, 25, 40, 50, 1615, '2026-01-05', '未收');
                """
            )
            conn.commit()
        finally:
            conn.close()

        db.init_db()
        bill = db.get_bill(1) or {}
        self.assertAlmostEqual(bill["total_amount"], 1615.0, places=2)
        self.assertAlmostEqual(bill["rent_amount"], 1500.0, places=2)
        self.assertEqual(bill.get("rent_start_date"), "")
        room = db.get_room(1) or {}
        self.assertAlmostEqual(room["monthly_rent"], 1500.0, places=2)

    def test_v5_bill_month_index_migration(self) -> None:
        """V4→V5：仅补 idx_bills_month，账单金额不变。"""
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        try:
            # 用 V4 完整表结构（含热水/周期列与可 NULL 抄表），但无 idx_bills_month。
            conn.executescript(
                """
                DROP TABLE IF EXISTS bills;
                DROP TABLE IF EXISTS meter_readings;
                DROP TABLE IF EXISTS rooms;
                CREATE TABLE rooms (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_no       TEXT    NOT NULL UNIQUE,
                    tenant_name   TEXT    NOT NULL DEFAULT '',
                    phone         TEXT    NOT NULL DEFAULT '',
                    monthly_rent  REAL    NOT NULL DEFAULT 0,
                    deposit       REAL    NOT NULL DEFAULT 0,
                    water_price   REAL    NOT NULL DEFAULT 0,
                    electric_price REAL   NOT NULL DEFAULT 0,
                    hot_water_price REAL  NOT NULL DEFAULT 0,
                    fixed_fee     REAL    NOT NULL DEFAULT 0,
                    start_date    TEXT    NOT NULL DEFAULT '',
                    end_date      TEXT    NOT NULL DEFAULT '',
                    next_pay_date TEXT    NOT NULL DEFAULT '',
                    status        TEXT    NOT NULL DEFAULT '在租'
                                          CHECK (status IN ('在租', '空置')),
                    notes         TEXT    NOT NULL DEFAULT ''
                );
                CREATE TABLE meter_readings (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id          INTEGER NOT NULL,
                    record_date      TEXT    NOT NULL,
                    water_reading    REAL,
                    electric_reading REAL,
                    hot_water_reading REAL,
                    notes            TEXT    NOT NULL DEFAULT '',
                    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE
                );
                CREATE TABLE bills (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id        INTEGER NOT NULL,
                    bill_month     TEXT    NOT NULL,
                    rent_amount    REAL    NOT NULL DEFAULT 0,
                    water_usage    REAL    NOT NULL DEFAULT 0,
                    water_fee      REAL    NOT NULL DEFAULT 0,
                    electric_usage REAL    NOT NULL DEFAULT 0,
                    electric_fee   REAL    NOT NULL DEFAULT 0,
                    hot_water_usage REAL   NOT NULL DEFAULT 0,
                    hot_water_fee  REAL    NOT NULL DEFAULT 0,
                    other_fee      REAL    NOT NULL DEFAULT 0,
                    total_amount   REAL    NOT NULL DEFAULT 0,
                    due_date       TEXT    NOT NULL DEFAULT '',
                    status         TEXT    NOT NULL DEFAULT '未收'
                                           CHECK (status IN ('未收', '已收')),
                    paid_date      TEXT    NOT NULL DEFAULT '',
                    reading_date   TEXT    NOT NULL DEFAULT '',
                    prev_water_reading     REAL,
                    prev_electric_reading  REAL,
                    current_water_reading  REAL,
                    current_electric_reading REAL,
                    prev_hot_water_reading REAL,
                    current_hot_water_reading REAL,
                    rent_start_date TEXT   NOT NULL DEFAULT '',
                    rent_end_date   TEXT   NOT NULL DEFAULT '',
                    rent_calc_note  TEXT   NOT NULL DEFAULT '',
                    FOREIGN KEY (room_id) REFERENCES rooms (id) ON DELETE CASCADE,
                    UNIQUE (room_id, bill_month)
                );
                CREATE INDEX IF NOT EXISTS idx_rooms_status_pay
                    ON rooms (status, next_pay_date);
                CREATE INDEX IF NOT EXISTS idx_rooms_status_end
                    ON rooms (status, end_date);
                CREATE INDEX IF NOT EXISTS idx_meter_room_date
                    ON meter_readings (room_id, record_date DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_bills_status_due
                    ON bills (status, due_date);
                PRAGMA user_version = 4;
                INSERT INTO rooms (
                    room_no, tenant_name, monthly_rent, water_price,
                    electric_price, hot_water_price, fixed_fee, status
                ) VALUES ('V5-1', '索引客', 1800, 5, 1.2, 8, 30, '在租');
                INSERT INTO bills (
                    room_id, bill_month, rent_amount, water_fee,
                    electric_fee, hot_water_fee, other_fee, total_amount,
                    due_date, status
                ) VALUES (
                    1, '2026-06', 1800, 20, 36, 16, 30, 1902,
                    '2026-06-05', '未收'
                );
                """
            )
            before_total = conn.execute(
                "SELECT total_amount FROM bills WHERE id = 1"
            ).fetchone()[0]
            before_indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='index' AND name='idx_bills_month'"
                )
            }
            version_before = int(
                conn.execute("PRAGMA user_version").fetchone()[0]
            )
            conn.commit()
        finally:
            conn.close()

        self.assertEqual(version_before, 4)
        self.assertEqual(before_indexes, set())
        self.assertAlmostEqual(before_total, 1902.0, places=2)

        db.init_db()

        check = sqlite3.connect(path)
        try:
            version_after = int(
                check.execute("PRAGMA user_version").fetchone()[0]
            )
            index_names = {
                row[0]
                for row in check.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type='index' AND name='idx_bills_month'"
                )
            }
            after_total = check.execute(
                "SELECT total_amount FROM bills WHERE id = 1"
            ).fetchone()[0]
        finally:
            check.close()

        self.assertEqual(version_after, db._SCHEMA_VERSION)
        self.assertEqual(version_after, db._SCHEMA_VERSION)
        self.assertIn("idx_bills_month", index_names)
        self.assertAlmostEqual(after_total, 1902.0, places=2)
        bill = db.get_bill(1) or {}
        self.assertAlmostEqual(bill["total_amount"], 1902.0, places=2)
        self.assertAlmostEqual(bill["rent_amount"], 1800.0, places=2)
        backups = [
            name
            for name in os.listdir(self._tmpdir.name)
            if f"pre-v{db._SCHEMA_VERSION}-from-v4" in name and ".bak" in name
        ]
        self.assertTrue(backups, "升级到当前版本前应生成 .bak 备份文件")

    def test_decimal_money_rounding_half_up(self) -> None:
        """舍入规则：ROUND_HALF_UP 到分（不是银行家舍入）。"""
        self.assertEqual(db.quantize_money("0.005"), Decimal("0.01"))
        self.assertEqual(db.quantize_money(0.005), Decimal("0.01"))
        self.assertEqual(db.quantize_money("1.234"), Decimal("1.23"))
        self.assertEqual(db.quantize_money("1.235"), Decimal("1.24"))
        self.assertEqual(db.money_float(0), 0.0)
        self.assertEqual(db.format_money(0), "¥0.00")

    def test_utility_fee_edge_prices_and_usage(self) -> None:
        """水电费：0 元、极小单价、大用量、多位小数单价。"""
        self.assertEqual(db.calc_utility_fee(0, 5), 0.0)
        self.assertEqual(db.calc_utility_fee(100, 0), 0.0)
        # 0.001 元/吨 × 3 吨 → 0.003 → 四舍五入到 0.00
        self.assertEqual(db.calc_utility_fee(3, "0.001"), 0.0)
        # 0.005 × 2 = 0.01（临界半入）；不可先把单价进成 0.01 再乘
        self.assertEqual(db.calc_utility_fee(2, "0.005"), 0.01)
        # 0.333 × 3 = 0.999 → 1.00
        self.assertEqual(db.calc_utility_fee(3, "0.333"), 1.0)
        # 多位小数单价：1.2345 × 10 = 12.345 → 12.35
        self.assertEqual(db.calc_utility_fee(10, "1.2345"), 12.35)
        # 大用量
        self.assertEqual(db.calc_utility_fee(100000, "1.23"), 123000.0)

    def test_sum_money_no_float_drift(self) -> None:
        """汇总累加 1000 次无 float 漂移。"""
        self.assertAlmostEqual(db.sum_money([0.1] * 1000), 100.0, places=2)
        self.assertAlmostEqual(db.sum_money([0.01] * 1000), 10.0, places=2)
        # 账单合计与通知/显示同源
        total = db._bill_total(1000, 0.1, 0.1, 0.1, hot_water_fee=0.1)
        self.assertAlmostEqual(total, 1000.4, places=2)
        self.assertEqual(db.format_money(total), "¥1,000.40")
        self.assertEqual(notifier._money_text(total), "¥1,000.40")

    def test_legacy_real_amounts_survive_reread(self) -> None:
        """旧库 REAL 金额读入后经 Decimal 转换，迁移前后到分一致。"""
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                """
                INSERT INTO rooms (
                    room_no, tenant_name, monthly_rent, water_price,
                    electric_price, fixed_fee, status
                ) VALUES ('DEC-1', '旧客', 1500.5, 5.55, 1.2, 50.05, '在租')
                """
            )
            conn.execute(
                """
                INSERT INTO bills (
                    room_id, bill_month, rent_amount, water_fee,
                    electric_fee, other_fee, total_amount, due_date, status
                ) VALUES (1, '2026-03', 1500.5, 25.55, 40.2, 50.05, 1616.3,
                          '2026-03-05', '未收')
                """
            )
            conn.commit()
            before = conn.execute(
                "SELECT monthly_rent, water_price, fixed_fee FROM rooms "
                "WHERE room_no = 'DEC-1'"
            ).fetchone()
            before_bill = conn.execute(
                "SELECT rent_amount, water_fee, electric_fee, other_fee, "
                "total_amount FROM bills WHERE bill_month = '2026-03'"
            ).fetchone()
        finally:
            conn.close()

        # 经 API 读出后 money_float / quantize 到分应与写入值一致
        room = db.get_room_by_no("DEC-1") or {}
        bill = db.get_bill_by_month(int(room["id"]), "2026-03") or {}

        self.assertAlmostEqual(before[0], 1500.5, places=2)
        self.assertAlmostEqual(
            db.money_float(room["monthly_rent"]), 1500.5, places=2
        )
        self.assertAlmostEqual(
            db.money_float(room["water_price"]), 5.55, places=2
        )
        self.assertAlmostEqual(
            db.money_float(before_bill[4]), 1616.3, places=2
        )
        self.assertAlmostEqual(
            db.money_float(bill.get("total_amount")), 1616.3, places=2
        )
        # 重新计算合计不得改变已存总额的分位
        recomputed = db._bill_total(
            bill["rent_amount"],
            bill["water_fee"],
            bill["electric_fee"],
            bill["other_fee"],
            bill.get("hot_water_fee") or 0,
        )
        self.assertAlmostEqual(recomputed, 1616.3, places=2)

    def test_billing_path_uses_decimal_fees(self) -> None:
        """出账路径：单价×用量入库金额与 Decimal 计算结果一致。"""
        room_id = db.add_room(
            "DEC-FEE",
            monthly_rent=1000,
            water_price="0.333",
            electric_price="1.235",
            hot_water_price="0.005",
            fixed_fee=0,
        )
        db.add_meter_reading(
            room_id,
            "2026-12-01",
            water_reading=10,
            electric_reading=100,
            hot_water_reading=1,
        )
        # add_room 会把单价规范到分：0.333→0.33，1.235→1.24，0.005→0.01
        room = db.get_room(room_id) or {}
        water_fee = db.calc_utility_fee(3, room["water_price"])
        electric_fee = db.calc_utility_fee(10, room["electric_price"])
        hot_fee = db.calc_utility_fee(2, room["hot_water_price"])
        self.assertEqual(water_fee, 0.99)  # 0.33 × 3
        self.assertEqual(electric_fee, 12.40)  # 1.24 × 10
        self.assertEqual(hot_fee, 0.02)  # 0.01 × 2
        bill_id = db.add_bill(
            room_id,
            "2026-12",
            rent_amount=1000,
            water_usage=3,
            water_fee=water_fee,
            electric_usage=10,
            electric_fee=electric_fee,
            hot_water_usage=2,
            hot_water_fee=hot_fee,
            other_fee=0,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        bill = db.get_bill(bill_id) or {}
        self.assertAlmostEqual(bill["water_fee"], 0.99, places=2)
        self.assertAlmostEqual(bill["electric_fee"], 12.40, places=2)
        self.assertAlmostEqual(bill["hot_water_fee"], 0.02, places=2)
        self.assertAlmostEqual(bill["total_amount"], 1013.41, places=2)


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BillingSafetyTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    print(f"\n红线专项测试全部通过：{result.testsRun} 项")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
