"""金额、租金周期、收款提醒与重叠校验的红线级自动化测试。

只依赖标准库与本目录 database/notifier，不启动 GUI。
运行：python3 test_billing_safety.py
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import traceback
import unittest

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
        reading_id, bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-12",
            rent_amount=1000,
            due_date="2026-12-15",
            reading_date="2026-12-12",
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
            "2026-12-12",
        )

        # 同月重复出账应整笔失败，且不能残留第二笔抄表。
        before = len(db.list_meter_readings(room_id))
        with self.assertRaises(ValueError):
            db.create_bill_with_optional_reading(
                room_id=room_id,
                bill_month="2026-12",
                rent_amount=1000,
                due_date="2026-12-15",
                reading_date="2026-12-12",
                current_water_reading=20,
                rent_start_date="2026-12-15",
                rent_end_date="2027-01-14",
                save_meter_reading=True,
            )
        self.assertEqual(len(db.list_meter_readings(room_id)), before)

    def test_future_meter_date_poisons_latest_and_overcharges(self) -> None:
        """红线复现：未来抄表日会盖过真实更新底数，导致下期水电多收。

        场景：提前出账把抄表日写成结算结束日 2027-01-14（读数 110）；
        之后真实补记 2026-12-20 的 125。按日期倒序“最新”仍是 110，
        下期从 130 计费时用量变成 20，而正确用量应为 5。
        """
        room_id = db.add_room(
            "Z-FUT",
            monthly_rent=1000,
            water_price=5,
            electric_price=1,
        )
        db.add_meter_reading(
            room_id,
            "2027-01-14",
            water_reading=110,
            notes="错误的未来抄表日",
        )
        db.add_meter_reading(
            room_id,
            "2026-12-20",
            water_reading=125,
            notes="真实抄表",
        )
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 110.0)
        self.assertEqual(latest["water"]["record_date"], "2027-01-14")

        current = 130.0
        poisoned_prev = float(latest["water"]["reading"])
        correct_prev = 125.0
        poisoned_usage = round(current - poisoned_prev, 2)
        correct_usage = round(current - correct_prev, 2)
        self.assertAlmostEqual(poisoned_usage, 20.0, places=2)
        self.assertAlmostEqual(correct_usage, 5.0, places=2)
        self.assertGreater(poisoned_usage, correct_usage)

    def test_same_day_readings_use_later_id_as_latest(self) -> None:
        """正确方案：抄表日用当天；同日多期靠更大 id 作为最新底数。"""
        room_id = db.add_room("Z-SAME", monthly_rent=1000)
        first = db.add_meter_reading(
            room_id,
            "2026-12-12",
            water_reading=110,
            notes="抄表出账（结算至 2027-01-14）",
        )
        second = db.add_meter_reading(
            room_id,
            "2026-12-12",
            water_reading=125,
            notes="抄表出账（结算至 2027-02-14）",
        )
        self.assertGreater(second, first)
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 125.0)
        self.assertEqual(latest["water"]["record_date"], "2026-12-12")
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
            if "pre-v4-from-v2" in name and ".bak" in name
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
