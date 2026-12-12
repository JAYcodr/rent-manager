"""P7：付款周期只改顺延和默认跨度，租金仍走原周期算法；续签不改金额。"""

from __future__ import annotations

import datetime as dt
import os
import sqlite3
import tempfile
import unittest

import database as db
from rentmgr.ui.formatters import add_months, add_one_month


class PayCycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rent_p7_")
        db.DB_PATH = os.path.join(self._tmp.name, "rent.db")
        db.init_db()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_month_end_advance_and_quarter_period_rent(self) -> None:
        self.assertEqual(add_one_month(dt.date(2026, 1, 31)), dt.date(2026, 2, 28))
        self.assertEqual(add_months(dt.date(2026, 1, 15), 3), dt.date(2026, 4, 15))
        self.assertEqual(add_months(dt.date(2026, 1, 31), 3), dt.date(2026, 4, 30))
        self.assertEqual(add_months(dt.date(2026, 12, 31), 12), dt.date(2027, 12, 31))
        start, end = db.default_rent_period_for_pay_day("2026-04", 30, 3)
        self.assertEqual(start, "2026-04-30")
        monthly = db.calculate_period_rent(1800, start, end)
        self.assertEqual(float(monthly["rent_amount"]), 5400.0)

    def test_quarter_room_default_span_and_renew_keeps_money(self) -> None:
        room_id = db.add_room(
            room_no="季-1",
            tenant_name="季客",
            monthly_rent=2000,
            deposit=2000,
            next_pay_date="2026-04-30",
            end_date="2026-12-31",
            pay_cycle=3,
            status=db.ROOM_STATUS_RENTED,
        )
        room = db.get_room(room_id)
        self.assertEqual(db.pay_cycle_months(room), 3)
        start, end = db.default_rent_period_for_pay_day(
            "2026-04", 30, db.pay_cycle_months(room)
        )
        rent = db.calculate_period_rent(room["monthly_rent"], start, end)
        bill_id = db.add_bill(
            room_id=room_id,
            bill_month="2026-04",
            rent_amount=rent["rent_amount"],
            due_date="2026-04-30",
            rent_start_date=start,
            rent_end_date=end,
        )
        bill = db.get_bill(bill_id)
        self.assertEqual(float(bill["rent_amount"]), float(rent["rent_amount"]))
        renewed = db.renew_room(room_id, 12)
        after = db.get_room(room_id)
        self.assertEqual(renewed["end_date"], "2027-12-31")
        self.assertEqual(float(after["monthly_rent"]), 2000)
        self.assertEqual(float(after["deposit"]), 2000)
        self.assertEqual(after["next_pay_date"], "2026-04-30")
        bill_after = db.get_bill(bill_id)
        self.assertEqual(float(bill_after["total_amount"]), float(bill["total_amount"]))

    def test_old_room_without_cycle_stays_monthly(self) -> None:
        room_id = db.add_room(room_no="月-1", monthly_rent=1500, status=db.ROOM_STATUS_RENTED)
        room = db.get_room(room_id)
        self.assertEqual(db.pay_cycle_months(room), 1)
        start, end = db.default_rent_period_for_pay_day("2026-05", 1)
        one = db.default_rent_period_for_pay_day("2026-05", 1, 1)
        self.assertEqual((start, end), one)

    def test_v9_upgrade_keeps_money_and_defaults_monthly(self) -> None:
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
            INSERT INTO rooms (room_no, tenant_name, monthly_rent, deposit, status)
            VALUES ('旧-9', '旧客', 1800, 1800, '在租');
            INSERT INTO bills (
                room_id, bill_month, rent_amount, water_fee, total_amount,
                due_date, status, tenant_name
            ) VALUES (1, '2026-01', 1800, 25.5, 1825.5, '2026-01-05', '未收', '旧客');
            PRAGMA user_version = 9;
            """
        )
        conn.commit()
        conn.close()
        db.init_db()
        room = db.list_rooms()[0]
        bill = db.list_bills()[0]
        self.assertEqual(float(bill["rent_amount"]), 1800)
        self.assertEqual(float(bill["water_fee"]), 25.5)
        self.assertEqual(float(bill["total_amount"]), 1825.5)
        self.assertEqual(db.pay_cycle_months(room), 1)
        with db.get_connection() as check:
            version = check.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, db._SCHEMA_VERSION)

    def test_version_10_without_advance_column_upgrades(self) -> None:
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
                fixed_fee_note TEXT NOT NULL DEFAULT '',
                pay_cycle INTEGER NOT NULL DEFAULT 1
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
            INSERT INTO rooms (room_no, tenant_name, monthly_rent, pay_cycle, status)
            VALUES ('旧-10', '旧客', 1600, 3, '在租');
            INSERT INTO bills (
                room_id, bill_month, rent_amount, total_amount, due_date, status, tenant_name
            ) VALUES (1, '2026-02', 1600, 1600, '2026-02-01', '未收', '旧客');
            PRAGMA user_version = 10;
            """
        )
        conn.commit()
        conn.close()
        db.init_db()
        bill = db.list_bills()[0]
        self.assertEqual(float(bill["total_amount"]), 1600)
        self.assertEqual(bill.get("pay_advance_to"), "")
        new_id = db.add_bill(room_id=1, bill_month="2026-05", rent_amount=4800, due_date="2026-05-01")
        self.assertEqual(float(db.get_bill(new_id)["rent_amount"]), 4800)
        with db.get_connection() as check:
            version = check.execute("PRAGMA user_version").fetchone()[0]
            columns = {row[1] for row in check.execute("PRAGMA table_info(bills)")}
        self.assertEqual(version, db._SCHEMA_VERSION)
        self.assertIn("pay_advance_to", columns)


class PayCycleGuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rent_p7_gui_")
        db.DB_PATH = os.path.join(self._tmp.name, "rent.db")
        db.init_db()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_quarter_settle_advances_three_months_and_undo_restores(self) -> None:
        import os
        import sys
        import tkinter as tk
        from unittest import mock

        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            self.skipTest("Linux 无 DISPLAY；请用 xvfb-run")
        try:
            root = tk.Tk()
            root.withdraw()
            root.destroy()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"Tk 不可用：{exc}")

        import main as app_main
        import notifier

        notifier.CONFIG_PATH = os.path.join(self._tmp.name, "notify_config.json")
        notifier.STATE_PATH = os.path.join(self._tmp.name, "notify_state.json")
        notifier.ensure_files()
        room_id = db.add_room(
            room_no="季-收",
            tenant_name="季客",
            monthly_rent=1800,
            next_pay_date="2026-04-30",
            pay_cycle=3,
            status=db.ROOM_STATUS_RENTED,
        )
        start, end = db.default_rent_period_for_pay_day("2026-04", 30, 3)
        rent = db.calculate_period_rent(1800, start, end)
        bill_id = db.add_bill(
            room_id=room_id,
            bill_month="2026-04",
            rent_amount=rent["rent_amount"],
            due_date="2026-04-30",
            rent_start_date=start,
            rent_end_date=end,
        )
        messagebox = mock.MagicMock()
        messagebox.askyesno.return_value = True
        patches = [
            mock.patch("rentmgr.ui.billing.messagebox", messagebox),
            mock.patch("rentmgr.ui.app.messagebox", messagebox),
            mock.patch.object(app_main.tk.Tk, "after", return_value="after-id"),
        ]
        for patcher in patches:
            patcher.start()
        app = None
        try:
            app = app_main.RentApp()
            app.update_idletasks()
            billing = app.billing_page
            billing.bill_tree.selection_set(str(bill_id))
            billing._update_bill_buttons()
            billing.mark_bill_paid()
            app.update_idletasks()
            room = db.get_room(room_id)
            self.assertEqual(
                room["next_pay_date"],
                add_months(dt.date(2026, 4, 30), 3).isoformat(),
            )
            billing.bill_tree.selection_set(str(bill_id))
            db.update_room(room_id, pay_cycle=1)
            billing.bill_tree.selection_set(str(bill_id))
            billing.undo_pay_advance()
            room = db.get_room(room_id)
            self.assertEqual(room["next_pay_date"], "2026-04-30")
            self.assertEqual(db.get_bill(bill_id)["pay_advance_to"], "")
            other_id = db.add_bill(
                room_id=room_id,
                bill_month="2026-08",
                rent_amount=1800,
                due_date="2026-08-30",
            )
            db.record_bill_payment(other_id, 1, "2026-08-30", "微信")
            self.assertEqual(db.get_bill(other_id)["status"], db.BILL_STATUS_PARTIAL)
            self.assertEqual(db.get_room(room_id)["next_pay_date"], "2026-04-30")
        finally:
            if app is not None:
                app.destroy()
            for patcher in reversed(patches):
                patcher.stop()


if __name__ == "__main__":
    unittest.main()
