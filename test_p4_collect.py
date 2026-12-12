"""P4：部分收款、抹零、撤销收款。应收合计和房租水电分项不得被改写。"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

import database as db


class CollectTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_p4_")
        self._old = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, "rent.db")
        db.init_db()
        self.room_id = db.add_room(
            room_no="收-1",
            tenant_name="收款客",
            monthly_rent=1800,
            next_pay_date="2026-03-05",
            status=db.ROOM_STATUS_RENTED,
        )
        self.bill_id = db.add_bill(
            room_id=self.room_id,
            bill_month="2026-03",
            rent_amount=1800,
            water_fee=25.5,
            due_date="2026-03-05",
        )

    def tearDown(self) -> None:
        db.DB_PATH = self._old
        self._tmpdir.cleanup()

    def test_partial_payment_keeps_receivable(self) -> None:
        before = db.get_bill(self.bill_id) or {}
        updated = db.record_bill_payment(
            self.bill_id, 500, "2026/3/6", "微信"
        )
        self.assertEqual(updated["status"], db.BILL_STATUS_PARTIAL)
        self.assertAlmostEqual(updated["total_amount"], before["total_amount"], places=2)
        self.assertAlmostEqual(updated["rent_amount"], 1800.0, places=2)
        self.assertAlmostEqual(updated["water_fee"], 25.5, places=2)
        self.assertAlmostEqual(updated["paid_amount"], 500.0, places=2)
        self.assertAlmostEqual(db.bill_outstanding(updated), 1325.5, places=2)
        self.assertEqual(updated["paid_date"], "2026-03-06")
        self.assertEqual(updated["payment_method"], "微信")
        overdue = db.get_overdue_bills("2026-03-10")
        self.assertEqual(len(overdue), 1)
        self.assertAlmostEqual(overdue[0]["outstanding_amount"], 1325.5, places=2)

    def test_second_payment_settles_without_changing_total(self) -> None:
        db.record_bill_payment(self.bill_id, 500, "2026-03-06", "现金")
        updated = db.record_bill_payment(self.bill_id, 1325.5, "2026-03-08", "转账")
        self.assertEqual(updated["status"], db.BILL_STATUS_PAID)
        self.assertAlmostEqual(updated["total_amount"], 1825.5, places=2)
        self.assertAlmostEqual(db.bill_outstanding(updated), 0.0, places=2)
        self.assertEqual(db.get_overdue_bills("2026-03-10"), [])

    def test_overpay_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            db.record_bill_payment(self.bill_id, 2000, "2026-03-06", "现金")
        bill = db.get_bill(self.bill_id) or {}
        self.assertEqual(bill["status"], db.BILL_STATUS_UNPAID)
        self.assertAlmostEqual(bill["paid_amount"], 0.0, places=2)

    def test_waive_does_not_change_line_items(self) -> None:
        updated = db.waive_bill_amount(self.bill_id, 0.5)
        self.assertAlmostEqual(updated["total_amount"], 1825.5, places=2)
        self.assertAlmostEqual(updated["rent_amount"], 1800.0, places=2)
        self.assertAlmostEqual(updated["water_fee"], 25.5, places=2)
        self.assertAlmostEqual(updated["waive_amount"], 0.5, places=2)
        self.assertAlmostEqual(db.bill_outstanding(updated), 1825.0, places=2)
        self.assertEqual(updated["status"], db.BILL_STATUS_UNPAID)

    def test_undo_clears_collection(self) -> None:
        db.record_bill_payment(self.bill_id, 500, "2026-03-06", "微信")
        db.waive_bill_amount(self.bill_id, 0.5)
        self.assertTrue(db.mark_bill_unpaid(self.bill_id))
        bill = db.get_bill(self.bill_id) or {}
        self.assertEqual(bill["status"], db.BILL_STATUS_UNPAID)
        self.assertAlmostEqual(bill["paid_amount"], 0.0, places=2)
        self.assertAlmostEqual(bill["waive_amount"], 0.0, places=2)
        self.assertEqual(bill["paid_date"], "")
        self.assertAlmostEqual(bill["total_amount"], 1825.5, places=2)

    def test_partial_bill_cannot_be_deleted_or_repriced(self) -> None:
        db.record_bill_payment(self.bill_id, 100, "2026-03-06", "现金")
        with self.assertRaises(ValueError):
            db.delete_bill(self.bill_id)
        with self.assertRaises(ValueError):
            db.update_bill(self.bill_id, rent_amount=1700)
        bill = db.get_bill(self.bill_id) or {}
        self.assertAlmostEqual(bill["rent_amount"], 1800.0, places=2)

    def test_v6_paid_bill_upgrade_keeps_money(self) -> None:
        path = os.path.join(self._tmpdir.name, "v6.db")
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
                    CHECK (status IN ('未收', '已收')),
                paid_date TEXT NOT NULL DEFAULT '',
                tenant_name TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO rooms (room_no, tenant_name, monthly_rent)
            VALUES ('旧收', '升级客', 1800);
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee, total_amount,
                due_date, status, paid_date, tenant_name
            ) VALUES (
                1, '2026-01', 1800, 25.5, 1825.5, '2026-01-05', '已收',
                '2026-01-06', '升级客'
            );
            PRAGMA user_version = 6;
            """
        )
        src.commit()
        src.close()
        db.DB_PATH = path
        db.init_db()
        bill = db.get_bill(1) or {}
        self.assertAlmostEqual(bill["total_amount"], 1825.5, places=2)
        self.assertAlmostEqual(bill["rent_amount"], 1800.0, places=2)
        self.assertAlmostEqual(bill["paid_amount"], 1825.5, places=2)
        self.assertEqual(bill["status"], db.BILL_STATUS_PAID)
        self.assertEqual(bill["tenant_name"], "升级客")
        with db.get_connection() as conn:
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = 'bills'"
            ).fetchone()[0]
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIn("部分收", str(sql))


if __name__ == "__main__":
    unittest.main()
