"""P3：租客快照、同月两张账、换表用量、V5 升到 V6 金额不变。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

import database as db


class P3HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_p3_", ignore_cleanup_errors=True
        )
        self._original = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._original
        self._tmpdir.cleanup()

    def test_bill_keeps_tenant_snapshot_after_room_rename(self) -> None:
        room_id = db.add_room("P3-1", tenant_name="旧客", monthly_rent=1000)
        bill_id = db.add_bill(
            room_id,
            "2026-03",
            rent_amount=1000,
            rent_start_date="2026-03-01",
            rent_end_date="2026-03-31",
        )
        db.update_room(room_id, tenant_name="新客")
        bill = db.get_bill(bill_id) or {}
        listed = db.list_bills(room_id=room_id)[0]
        self.assertEqual(bill["tenant_name"], "旧客")
        self.assertEqual(listed["tenant_name"], "旧客")
        self.assertAlmostEqual(bill["total_amount"], 1000.0, places=2)

    def test_same_month_allowed_only_when_periods_do_not_overlap(self) -> None:
        room_id = db.add_room("P3-2", monthly_rent=1000)
        db.add_bill(
            room_id,
            "2026-04",
            rent_amount=500,
            rent_start_date="2026-04-01",
            rent_end_date="2026-04-14",
        )
        second = db.add_bill(
            room_id,
            "2026-04",
            rent_amount=500,
            rent_start_date="2026-04-15",
            rent_end_date="2026-04-30",
        )
        self.assertGreater(second, 0)
        with self.assertRaises(ValueError):
            db.add_bill(
                room_id,
                "2026-04",
                rent_amount=100,
                rent_start_date="2026-04-10",
                rent_end_date="2026-04-20",
            )

    def test_meter_replace_usage_and_next_baseline(self) -> None:
        room_id = db.add_room(
            "P3-3", monthly_rent=0, water_price=5, status=db.ROOM_STATUS_RENTED
        )
        db.add_meter_reading(room_id, "2026-01-01", water_reading=100)
        # 旧表 100→130，新表从 2 走到 5，用量 30+3=33，水费 165。
        reading_id, bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-02",
            rent_amount=0,
            water_usage=33,
            water_fee=165,
            total_amount=165,
            due_date="2026-02-01",
            reading_date="2026-02-01",
            prev_water_reading=100,
            current_water_reading=5,
            rent_start_date="2026-02-01",
            rent_end_date="2026-02-28",
            save_meter_reading=True,
            meter_replacement={
                "water_replaced": True,
                "water_old_final": 130,
                "water_new_start": 2,
            },
        )
        self.assertIsNotNone(reading_id)
        bill = db.get_bill(bill_id) or {}
        self.assertAlmostEqual(bill["water_fee"], 165.0, places=2)
        self.assertAlmostEqual(bill["total_amount"], 165.0, places=2)
        latest = db.get_latest_utility_readings(room_id)
        self.assertAlmostEqual(float(latest["water"]["reading"]), 5.0, places=2)
        with self.assertRaises(ValueError):
            db.add_meter_reading(room_id, "2026-02-02", water_reading=4)

    def test_v5_upgrade_keeps_money_and_fills_tenant(self) -> None:
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA user_version = 5")
        conn.commit()
        conn.close()
        # 当前库已是 V6。另建一份 V5 结构库再升级。
        v5 = os.path.join(self._tmpdir.name, "v5.db")
        src = sqlite3.connect(v5)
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
                status TEXT NOT NULL DEFAULT '未收',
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
                UNIQUE (room_id, bill_month)
            );
            INSERT INTO rooms (room_no, tenant_name, monthly_rent)
            VALUES ('旧-1', '升级客', 1800);
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee, total_amount, due_date
            ) VALUES (1, '2026-01', 1800, 25.5, 1825.5, '2026-01-05');
            PRAGMA user_version = 5;
            """
        )
        src.commit()
        src.close()
        db.DB_PATH = v5
        db.init_db()
        bill = db.get_bill(1) or {}
        self.assertEqual(bill["tenant_name"], "升级客")
        self.assertAlmostEqual(bill["rent_amount"], 1800.0, places=2)
        self.assertAlmostEqual(bill["water_fee"], 25.5, places=2)
        self.assertAlmostEqual(bill["total_amount"], 1825.5, places=2)
        with db.get_connection() as upgraded:
            version = int(upgraded.execute("PRAGMA user_version").fetchone()[0])
            sql = upgraded.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'bills'"
            ).fetchone()[0]
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertNotIn("UNIQUE", str(sql).upper())


if __name__ == "__main__":
    unittest.main()
