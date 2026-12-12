"""P2 体验：日期写法、首页拆分、空置租金、微信账单文案、即时计算。"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import unittest

import database as db
from rentmgr.domain.norms import parse_user_date, parse_user_month
from rentmgr.services.warnings import split_home_warnings


class P2DomainTests(unittest.TestCase):
    def test_loose_dates_normalize(self) -> None:
        self.assertEqual(parse_user_date("2026/1/2").isoformat(), "2026-01-02")
        self.assertEqual(parse_user_date("2026.1.2").isoformat(), "2026-01-02")
        self.assertEqual(parse_user_date("2026年1月2日").isoformat(), "2026-01-02")
        self.assertEqual(parse_user_month("2026/1"), "2026-01")
        with self.assertRaises(ValueError):
            parse_user_date("2026年13月40日")


class P2WarningSplitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_p2_", ignore_cleanup_errors=True
        )
        self._original = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._original
        self._tmpdir.cleanup()

    def test_unpaid_bill_stays_in_collect_only(self) -> None:
        today = dt.date.today()
        room_id = db.add_room(
            room_no="P2-1",
            tenant_name="甲",
            monthly_rent=1000,
            status=db.ROOM_STATUS_RENTED,
            next_pay_date=today.isoformat(),
        )
        bill_id = db.add_bill(
            room_id=room_id,
            bill_month=today.strftime("%Y-%m"),
            rent_amount=1000,
            total_amount=1000,
            due_date=today.isoformat(),
            status=db.BILL_STATUS_UNPAID,
        )
        split = split_home_warnings(db.get_startup_warnings())
        collect_ids = {int(row["id"]) for row in split["collect_bills"]}
        issue_ids = {int(row["id"]) for row in split["issue_rooms"]}
        self.assertIn(bill_id, collect_ids)
        self.assertNotIn(room_id, issue_ids)
        self.assertEqual(
            split["pending_count"],
            len(split["collect_bills"])
            + len(split["issue_rooms"])
            + len(split["expiring_contracts"]),
        )


def _gui_available() -> bool:
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.destroy()
        return True
    except Exception:
        return False


@unittest.skipUnless(_gui_available(), "当前环境没有可用的 Tk 显示")
class P2GuiTests(unittest.TestCase):
    def setUp(self) -> None:
        import tkinter as tk

        from rentmgr.ui.app import RentApp

        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_p2_gui_", ignore_cleanup_errors=True
        )
        self._original = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()
        self.app = RentApp()
        self.app.withdraw()
        self.root = self.app

    def tearDown(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass
        db.DB_PATH = self._original
        self._tmpdir.cleanup()

    def test_vacant_room_allows_empty_rent_and_slash_date(self) -> None:
        from rentmgr.ui.dialogs.room import RoomDialog

        dialog = RoomDialog(self.app, None)
        dialog.vars["room_no"].set("空-1")
        dialog.vars["status"].set(db.ROOM_STATUS_VACANT)
        dialog.vars["monthly_rent"].set("")
        dialog.vars["start_date"].set("2026/1/2")
        dialog._save()
        self.assertTrue(dialog.saved)
        room = db.list_rooms()[0]
        self.assertEqual(room["monthly_rent"], 0)
        self.assertEqual(room["start_date"], "2026-01-02")

    def test_rented_room_requires_rent(self) -> None:
        from rentmgr.ui.dialogs.room import RoomDialog
        from unittest import mock

        dialog = RoomDialog(self.app, None)
        dialog.vars["room_no"].set("租-1")
        dialog.vars["status"].set(db.ROOM_STATUS_RENTED)
        dialog.vars["monthly_rent"].set("")
        with mock.patch("rentmgr.ui.dialogs.room.messagebox.showwarning"):
            dialog._save()
        self.assertFalse(dialog.saved)

    def test_live_calc_matches_manual_total_and_wechat_omits_unused_hot(self) -> None:
        room_id = db.add_room(
            room_no="算-1",
            tenant_name="乙",
            monthly_rent=2000,
            water_price=5,
            electric_price=1,
            hot_water_price=0,
            fixed_fee=50,
            status=db.ROOM_STATUS_RENTED,
            next_pay_date="2026-03-01",
            start_date="2026-03-01",
        )
        db.add_meter_reading(
            room_id, "2026-02-01", water_reading=100, electric_reading=1000
        )
        self.app.refresh_all()
        page = self.app.billing_page
        page.focus_room(room_id)
        page.bill_month_var.set("2026/3")
        page.due_date_var.set("2026/3/1")
        page.rent_start_var.set("2026/3/1")
        page.rent_end_var.set("2026/3/31")
        page.water_var.set("110")
        page.electric_var.set("1050")
        page.hot_water_var.set("")
        page.extra_fee_var.set("0")
        page._last_synced_bill_month = "2026-03"
        page.preview_bill()
        self.assertTrue(page._preview_shown)
        # 2000 + 冷水 10*5 + 电 50*1 + 固定 50 = 2150
        self.assertIn("2,150.00", page.result_vars["total"].get().replace("¥", ""))
        page.generate_bill()
        bill = db.list_bills(room_id=room_id)[0]
        room = db.get_room(room_id) or {}
        text = page._build_wechat_text(bill, room)
        self.assertNotIn("热水", text)
        self.assertIn("单价", text)
        self.assertNotIn("签字", text)


if __name__ == "__main__":
    unittest.main()
