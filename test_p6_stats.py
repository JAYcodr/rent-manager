"""P6：看板只汇总已有金额，支出和模板不影响历史账单，旧库升级后金额不变。"""

from __future__ import annotations

import base64
import os
import sqlite3
import tempfile
import unittest

import database as db
import exporter


# 1x1 PNG
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class StatsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rent_p6_")
        db.DB_PATH = os.path.join(self._tmp.name, "rent.db")
        db.init_db()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dashboard_sums_existing_bill_money_only(self) -> None:
        room_id = db.add_room(
            room_no="统-1",
            tenant_name="看板",
            monthly_rent=1000,
            status=db.ROOM_STATUS_RENTED,
        )
        bill_id = db.add_bill(
            room_id=room_id,
            bill_month="2026-03",
            rent_amount=1000,
            water_fee=20,
            electric_fee=30,
            other_fee=0,
            due_date="2026-03-05",
        )
        before = db.get_bill(bill_id)
        db.record_bill_payment(bill_id, 400, paid_date="2026-03-08")
        db.add_expense(expense_date="2026-03-10", amount=50, category="维修")
        summary = db.year_summary(2026)
        after = db.get_bill(bill_id)
        self.assertEqual(float(after["rent_amount"]), float(before["rent_amount"]))
        self.assertEqual(float(after["water_fee"]), 20)
        self.assertEqual(float(after["electric_fee"]), 30)
        self.assertEqual(float(after["total_amount"]), float(before["total_amount"]))
        self.assertEqual(summary["collected"], 400)
        self.assertEqual(summary["outstanding"], float(db.bill_outstanding(after)))
        self.assertEqual(summary["expenses"], 50)
        self.assertEqual(summary["net_income"], 350)

    def test_template_does_not_change_existing_room_until_applied(self) -> None:
        room_id = db.add_room(
            room_no="模-1",
            monthly_rent=1800,
            water_price=5,
            status=db.ROOM_STATUS_VACANT,
        )
        db.add_charge_template(
            name="标准间",
            monthly_rent=2000,
            water_price=6,
            electric_price=1,
            hot_water_price=0,
            fixed_fee=20,
        )
        room = db.get_room(room_id)
        self.assertEqual(float(room["monthly_rent"]), 1800)
        self.assertEqual(float(room["water_price"]), 5)
        template = db.list_charge_templates()[0]
        db.update_room(
            room_id,
            monthly_rent=template["monthly_rent"],
            water_price=template["water_price"],
        )
        updated = db.get_room(room_id)
        self.assertEqual(float(updated["monthly_rent"]), 2000)
        self.assertEqual(float(updated["water_price"]), 6)

    def test_receipt_embeds_qr_and_remembers_payee(self) -> None:
        room_id = db.add_room(room_no="收-1", monthly_rent=900, status=db.ROOM_STATUS_RENTED)
        bill_id = db.add_bill(
            room_id=room_id,
            bill_month="2026-04",
            rent_amount=900,
            due_date="2026-04-05",
        )
        qr = os.path.join(self._tmp.name, "qr.png")
        with open(qr, "wb") as handle:
            handle.write(_PNG)
        db.install_receipt_image("qr", qr)
        db.save_payee_name("王收款")
        self.assertEqual(db.load_receipt_prefs()["payee_name"], "王收款")
        path = exporter.export_bill_print_html(bill_id, payee_name="王收款")
        with open(path, encoding="utf-8") as handle:
            html = handle.read()
        self.assertIn("收款码", html)
        self.assertIn("data:image/png;base64,", html)
        self.assertIn("王收款", html)
        saved = db.save_qr_copy(os.path.join(self._tmp.name, "收款码.png"))
        self.assertTrue(os.path.isfile(saved))
        self.assertGreater(os.path.getsize(saved), 0)

    def test_v8_upgrade_keeps_money(self) -> None:
        path = db.DB_PATH
        if os.path.exists(path):
            os.remove(path)
        conn = sqlite3.connect(path)
        conn.executescript(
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
                notes TEXT NOT NULL DEFAULT '',
                fixed_fee_note TEXT NOT NULL DEFAULT ''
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
                pay_advance_from TEXT NOT NULL DEFAULT '',
                extra_fee_note TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO rooms (room_no, tenant_name, monthly_rent, status)
            VALUES ('旧-8', '旧客', 1800, '在租');
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee, total_amount,
                due_date, status, tenant_name
            ) VALUES (1, '2026-01', 1800, 25.5, 1825.5, '2026-01-05', '未收', '旧客');
            PRAGMA user_version = 8;
            """
        )
        conn.commit()
        conn.close()
        db.init_db()
        bill = db.list_bills()[0]
        self.assertEqual(float(bill["rent_amount"]), 1800)
        self.assertEqual(float(bill["water_fee"]), 25.5)
        self.assertEqual(float(bill["total_amount"]), 1825.5)
        with db.get_connection() as check:
            version = check.execute("PRAGMA user_version").fetchone()[0]
            tables = {
                row["name"]
                for row in check.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIn("expenses", tables)
        self.assertIn("charge_templates", tables)


if __name__ == "__main__":
    unittest.main()
