"""P5：退租应退、换租客不改旧账单租客名、批量出账、杂费说明。"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import tempfile
import unittest

import database as db


class CheckoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_p5_")
        self._old = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, "rent.db")
        db.init_db()
        self.today = dt.date.today().isoformat()

    def tearDown(self) -> None:
        db.DB_PATH = self._old
        self._tmpdir.cleanup()

    def test_checkout_refund_uses_period_rent_and_outstanding(self) -> None:
        start = (dt.date.today() - dt.timedelta(days=10)).isoformat()
        room_id = db.add_room(
            room_no="退-1",
            tenant_name="旧租客",
            monthly_rent=3000,
            deposit=3000,
            water_price=5,
            start_date=start,
            status=db.ROOM_STATUS_RENTED,
            fixed_fee_note="含网费",
        )
        db.add_meter_reading(room_id, start, 10, 100, "底数")
        result = db.checkout_room(
            room_id,
            self.today,
            water=16,
            electric=100,
            deduction_amount=100,
            deduction_note="清洁",
        )
        rent = db.calculate_period_rent(3000, start, self.today)
        expected_final = db.sum_money(
            (rent["rent_amount"], 30, 0, 0), field="total_amount"
        )
        self.assertAlmostEqual(result["final_total"], expected_final, places=2)
        self.assertAlmostEqual(result["unpaid_amount"], expected_final, places=2)
        self.assertAlmostEqual(
            result["refund_amount"],
            db.money_float(3000 - expected_final - 100),
            places=2,
        )
        room = db.get_room(room_id) or {}
        self.assertEqual(room["status"], db.ROOM_STATUS_VACANT)
        bill = db.get_bill(int(result["final_bill_id"])) or {}
        self.assertEqual(bill["tenant_name"], "旧租客")
        self.assertAlmostEqual(bill["rent_amount"], float(rent["rent_amount"]), places=2)
        self.assertAlmostEqual(bill["water_fee"], 30.0, places=2)
        self.assertEqual(bill["extra_fee_note"], "含网费")

    def test_move_in_keeps_old_bill_tenant(self) -> None:
        room_id = db.add_room(
            room_no="换-1",
            tenant_name="旧租客",
            monthly_rent=1800,
            start_date="2026-11-05",
            status=db.ROOM_STATUS_RENTED,
        )
        bill_id = db.add_bill(
            room_id,
            "2026-11",
            rent_amount=1800,
            due_date="2026-11-05",
            rent_start_date="2026-11-05",
            rent_end_date="2026-12-04",
        )
        db.checkout_room(room_id, self.today)
        db.move_in_tenant(
            room_id,
            "新租客",
            monthly_rent=2000,
            deposit=2000,
            start_date=self.today,
        )
        bill = db.get_bill(bill_id) or {}
        self.assertEqual(bill["tenant_name"], "旧租客")
        room = db.get_room(room_id) or {}
        self.assertEqual(room["tenant_name"], "新租客")
        self.assertEqual(room["status"], db.ROOM_STATUS_RENTED)
        listed = db.list_bills(room_id=room_id)
        old = [row for row in listed if int(row["id"]) == bill_id][0]
        self.assertEqual(old["tenant_name"], "旧租客")

    def test_move_in_lower_reading_keeps_room_vacant(self) -> None:
        room_id = db.add_room(
            room_no="底-1",
            tenant_name="旧租客",
            monthly_rent=1500,
            status=db.ROOM_STATUS_RENTED,
            start_date="2026-01-01",
        )
        db.add_meter_reading(room_id, "2026-01-01", 20, 40, "底数")
        db.checkout_room(room_id, self.today)
        with self.assertRaises(ValueError):
            db.move_in_tenant(
                room_id,
                "新租客",
                monthly_rent=1600,
                deposit=1600,
                start_date=self.today,
                water=10,
                electric=40,
            )
        room = db.get_room(room_id) or {}
        self.assertEqual(room["status"], db.ROOM_STATUS_VACANT)
        self.assertNotEqual(room.get("tenant_name"), "新租客")

    def test_move_in_rolls_back_if_reading_write_stops(self) -> None:
        room_id = db.add_room(
            room_no="住-滚",
            tenant_name="旧租客",
            monthly_rent=1500,
            status=db.ROOM_STATUS_RENTED,
            start_date="2026-01-01",
        )
        db.add_meter_reading(room_id, "2026-01-01", 20, 40, "底数")
        db.checkout_room(room_id, self.today)
        before = len(db.list_meter_readings(room_id))

        def stop(name: str) -> None:
            if name == "after_move_in_before_reading":
                raise RuntimeError("模拟入住中断")

        old_hook = db._CRASH_HOOK
        db._CRASH_HOOK = stop
        try:
            with self.assertRaises(RuntimeError):
                db.move_in_tenant(
                    room_id,
                    "新租客",
                    monthly_rent=1600,
                    deposit=1600,
                    start_date=self.today,
                    water=21,
                    electric=41,
                )
        finally:
            db._CRASH_HOOK = old_hook
        room = db.get_room(room_id) or {}
        self.assertEqual(room["status"], db.ROOM_STATUS_VACANT)
        self.assertNotEqual(room.get("tenant_name"), "新租客")
        self.assertEqual(len(db.list_meter_readings(room_id)), before)

    def test_checkout_rolls_back_when_vacate_fails(self) -> None:
        room_id = db.add_room(
            room_no="滚-1",
            tenant_name="在住",
            monthly_rent=2000,
            deposit=2000,
            status=db.ROOM_STATUS_RENTED,
            start_date="2026-01-01",
        )
        before = len(db.list_bills(room_id=room_id))

        def fail_vacate(*_args, **_kwargs):
            raise RuntimeError("模拟停用失败")

        from unittest import mock

        with mock.patch("rentmgr.services.checkout.update_room", side_effect=fail_vacate):
            with self.assertRaises(RuntimeError):
                db.checkout_room(room_id, self.today)
        room = db.get_room(room_id) or {}
        self.assertEqual(room["status"], db.ROOM_STATUS_RENTED)
        self.assertEqual(len(db.list_bills(room_id=room_id)), before)
        conn = sqlite3.connect(db.DB_PATH)
        try:
            settlements = conn.execute("SELECT COUNT(*) FROM settlements").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(int(settlements), 0)

    def test_batch_bill_matches_existing_formula(self) -> None:
        room_id = db.add_room(
            room_no="批-1",
            tenant_name="批量客",
            monthly_rent=1800,
            water_price=4,
            electric_price=1,
            fixed_fee=50,
            next_pay_date="2026-12-05",
            start_date="2026-01-05",
            status=db.ROOM_STATUS_RENTED,
            fixed_fee_note="物业",
        )
        db.add_meter_reading(room_id, "2026-11-05", 10, 100, "上期")
        result = db.batch_create_bills(
            "2026-12",
            [{"room_id": room_id, "water": 12, "electric": 130, "hot_water": ""}],
        )
        self.assertEqual(len(result["done"]), 1)
        bill = db.get_bill(int(result["done"][0]["bill_id"])) or {}
        start, end = db.default_rent_period_for_pay_day("2026-12", 5)
        rent = db.calculate_period_rent(1800, start, end)
        self.assertAlmostEqual(bill["rent_amount"], float(rent["rent_amount"]), places=2)
        self.assertAlmostEqual(bill["water_fee"], 8.0, places=2)
        self.assertAlmostEqual(bill["electric_fee"], 30.0, places=2)
        self.assertAlmostEqual(bill["other_fee"], 50.0, places=2)
        self.assertEqual(bill["extra_fee_note"], "物业")
        again = db.batch_create_bills(
            "2026-12",
            [{"room_id": room_id, "water": 13, "electric": 140}],
        )
        self.assertEqual(again["done"], [])
        self.assertEqual(again["skipped"][0]["reason"], "本月已有账单")
        same = db.get_bill(int(bill["id"])) or {}
        self.assertAlmostEqual(same["total_amount"], bill["total_amount"], places=2)

    def test_v7_upgrade_keeps_money_and_adds_notes(self) -> None:
        path = os.path.join(self._tmpdir.name, "v7.db")
        src = sqlite3.connect(path)
        src.executescript(
            """
            CREATE TABLE rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_no TEXT NOT NULL UNIQUE,
                tenant_name TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                monthly_rent REAL NOT NULL DEFAULT 0,
                deposit REAL NOT NULL DEFAULT 0,
                water_price REAL NOT NULL DEFAULT 0,
                electric_price REAL NOT NULL DEFAULT 0,
                hot_water_price REAL NOT NULL DEFAULT 0,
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
                water_reading REAL,
                electric_reading REAL,
                hot_water_reading REAL,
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
                hot_water_usage REAL NOT NULL DEFAULT 0,
                hot_water_fee REAL NOT NULL DEFAULT 0,
                other_fee REAL NOT NULL DEFAULT 0,
                total_amount REAL NOT NULL DEFAULT 0,
                due_date TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '未收'
                    CHECK (status IN ('未收', '部分收', '已收')),
                paid_date TEXT NOT NULL DEFAULT '',
                reading_date TEXT NOT NULL DEFAULT '',
                prev_water_reading REAL,
                prev_electric_reading REAL,
                current_water_reading REAL,
                current_electric_reading REAL,
                prev_hot_water_reading REAL,
                current_hot_water_reading REAL,
                rent_start_date TEXT NOT NULL DEFAULT '',
                rent_end_date TEXT NOT NULL DEFAULT '',
                rent_calc_note TEXT NOT NULL DEFAULT '',
                tenant_name TEXT NOT NULL DEFAULT '',
                paid_amount REAL NOT NULL DEFAULT 0,
                waive_amount REAL NOT NULL DEFAULT 0,
                payment_method TEXT NOT NULL DEFAULT '',
                pay_advanced INTEGER NOT NULL DEFAULT 0,
                pay_advance_from TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO rooms (room_no, tenant_name, monthly_rent, deposit)
            VALUES ('旧结', '升级客', 1800, 1800);
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee, total_amount, tenant_name
            ) VALUES (1, '2026-01', 1800, 25.5, 1825.5, '升级客');
            PRAGMA user_version = 7;
            """
        )
        src.commit()
        src.close()
        db.DB_PATH = path
        db.init_db()
        bill = db.get_bill(1) or {}
        self.assertAlmostEqual(bill["total_amount"], 1825.5, places=2)
        self.assertAlmostEqual(bill["rent_amount"], 1800.0, places=2)
        self.assertEqual(bill["tenant_name"], "升级客")
        self.assertEqual(bill.get("extra_fee_note") or "", "")
        room = db.get_room(1) or {}
        self.assertEqual(room.get("fixed_fee_note") or "", "")
        with db.get_connection() as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIn("settlements", tables)


if __name__ == "__main__":
    unittest.main()
