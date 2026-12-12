"""核心主流程 GUI 自动化（真实 tkinter 窗口）。

Linux CI 用 xvfb-run 提供虚拟显示；Windows 上若 Tk 无法初始化则跳过并说明。
对话框 messagebox 全部 mock，避免阻塞。

覆盖：新增房源→建租客/选房→改月份→预览→生成账单→标记已收→首页提醒
→再生成下一期→逾期提醒；以及账单列表金额合计与列表一致。

运行：
  Linux:  xvfb-run -a python3 test_gui_billing_flow.py
  Windows: python test_gui_billing_flow.py
"""

from __future__ import annotations

import datetime as dt
import importlib
import os
import sys
import tempfile
import traceback
import unittest
from unittest import mock

# B5 后 messagebox 分散在 UI 子模块；测试需同时 patch，避免真实弹窗阻塞。
_MESSAGEBOX_MODULE_NAMES = (
    "main",
    "rentmgr.ui.app",
    "rentmgr.ui.billing",
    "rentmgr.ui.dialogs.room",
    "rentmgr.ui.dialogs.meter",
    "rentmgr.ui.dialogs.meter_history",
    "rentmgr.ui.dialogs.notify",
)

# ---------------------------------------------------------------------------
# 显示可用性：无 DISPLAY 的 Linux / Tk 初始化失败时跳过（Windows CI 合理跳过）
# ---------------------------------------------------------------------------

_GUI_SKIP_REASON = ""


def _probe_tk() -> bool:
    global _GUI_SKIP_REASON
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        _GUI_SKIP_REASON = (
            "Linux 无 DISPLAY；请用 xvfb-run -a 运行本测试。"
        )
        return False
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        return True
    except Exception as exc:  # noqa: BLE001 — 探测显示环境
        _GUI_SKIP_REASON = (
            f"当前环境无法初始化 Tk 窗口（{type(exc).__name__}: {exc}）。"
            "Windows CI 无交互桌面时跳过 GUI 用例；Linux 请确认已装 python3-tk 并用 xvfb-run。"
        )
        return False


_GUI_AVAILABLE = _probe_tk()


@unittest.skipUnless(_GUI_AVAILABLE, _GUI_SKIP_REASON or "Tk 不可用")
class GuiBillingFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_gui_")
        self._db_path = os.path.join(self._tmpdir.name, "rent.db")

        import database as db
        import main as app_main
        import notifier

        self.db = db
        self.app_main = app_main
        self.notifier = notifier

        self._original_db = db.DB_PATH
        db.DB_PATH = self._db_path
        db.init_db()

        # 通知状态/配置写入临时目录，避免污染仓库
        self._original_notify_config = notifier.CONFIG_PATH
        self._original_notify_state = notifier.STATE_PATH
        notifier.CONFIG_PATH = os.path.join(self._tmpdir.name, "notify_config.json")
        notifier.STATE_PATH = os.path.join(self._tmpdir.name, "notify_state.json")
        notifier.ensure_files()

        self.messagebox = mock.MagicMock()
        self.messagebox.askyesno.return_value = True
        self.messagebox.showinfo.return_value = "ok"
        self.messagebox.showwarning.return_value = "ok"
        self.messagebox.showerror.return_value = "ok"
        self._messagebox_patches = [
            mock.patch.object(
                importlib.import_module(name), "messagebox", self.messagebox
            )
            for name in _MESSAGEBOX_MODULE_NAMES
        ]
        for patcher in self._messagebox_patches:
            patcher.start()

        # 禁用自动通知轮询，测试里手动 refresh
        self._after_patch = mock.patch.object(
            app_main.tk.Tk, "after", autospec=True, return_value="after-id"
        )
        self._after_patch.start()

        self.app = app_main.RentApp()
        self.app.update_idletasks()

    def tearDown(self) -> None:
        try:
            if getattr(self, "app", None) is not None:
                try:
                    self.app.destroy()
                except Exception:
                    pass
        finally:
            self._after_patch.stop()
            for patcher in reversed(getattr(self, "_messagebox_patches", [])):
                patcher.stop()
            self.db.DB_PATH = self._original_db
            self.notifier.CONFIG_PATH = self._original_notify_config
            self.notifier.STATE_PATH = self._original_notify_state
            self._tmpdir.cleanup()

    def _pump(self) -> None:
        self.app.update()
        self.app.update_idletasks()

    def test_core_billing_flow_and_footer_total(self) -> None:
        today = dt.date.today()
        import calendar as cal

        # 用固定交租日号，便于构造逾期
        pay_day = max(1, min(28, today.day))
        first_this = today.replace(day=1)
        prev_month_last = first_this - dt.timedelta(days=1)
        bill_month_1 = prev_month_last.strftime("%Y-%m")
        due_1 = dt.date(
            prev_month_last.year,
            prev_month_last.month,
            min(pay_day, cal.monthrange(prev_month_last.year, prev_month_last.month)[1]),
        )
        # 保证逾期：若 due_1 >= today（极少见），再往前推一个月
        if due_1 >= today:
            earlier = due_1.replace(day=1) - dt.timedelta(days=1)
            due_1 = dt.date(
                earlier.year,
                earlier.month,
                min(pay_day, cal.monthrange(earlier.year, earlier.month)[1]),
            )
            bill_month_1 = due_1.strftime("%Y-%m")

        rent_start_1 = due_1
        rent_end_1 = self.app_main.default_rent_end_date(rent_start_1)
        next_month_start = rent_end_1 + dt.timedelta(days=1)
        bill_month_2 = next_month_start.strftime("%Y-%m")
        due_2 = next_month_start
        rent_end_2 = self.app_main.default_rent_end_date(due_2)

        # 1) 经 RoomDialog 新增房源 + 租客 + 初始抄表
        self.app.switch_tab("rooms")
        self._pump()
        dialog = self.app_main.RoomDialog(self.app, None)
        self._pump()
        dialog.vars["room_no"].set("GUI-101")
        dialog.vars["tenant_name"].set("测试租客")
        dialog.vars["monthly_rent"].set("2000")
        dialog.vars["deposit"].set("4000")
        dialog.vars["water_price"].set("5")
        dialog.vars["electric_price"].set("1")
        dialog.vars["hot_water_price"].set("10")
        dialog.vars["fixed_fee"].set("50")
        dialog.vars["start_date"].set(due_1.isoformat())
        dialog.vars["next_pay_date"].set(due_1.isoformat())
        dialog.vars["status"].set(self.db.ROOM_STATUS_RENTED)
        dialog.vars["init_water"].set("100")
        dialog.vars["init_electric"].set("1000")
        dialog.vars["init_hot_water"].set("20")
        dialog._save()
        self._pump()
        self.assertTrue(dialog.saved)
        self.app.refresh_all()
        self._pump()

        rooms = self.db.list_rooms()
        self.assertEqual(len(rooms), 1)
        room = rooms[0]
        self.assertEqual(room["room_no"], "GUI-101")
        self.assertEqual(room["tenant_name"], "测试租客")

        # 2) 出账页：选房 → 改月份 → 预览 → 生成
        self.app.switch_tab("billing")
        self._pump()
        billing = self.app.billing_page
        billing.refresh_room_choices()
        self._pump()
        self.assertIsNotNone(billing.current_room)

        billing.bill_month_var.set(bill_month_1)
        billing.due_date_var.set(due_1.isoformat())
        billing.rent_start_var.set(rent_start_1.isoformat())
        billing.rent_end_var.set(rent_end_1.isoformat())
        billing.water_var.set("110")
        billing.electric_var.set("1050")
        billing.hot_water_var.set("22")
        billing.extra_fee_var.set("0")
        billing._last_synced_bill_month = bill_month_1

        billing.preview_bill()
        self._pump()
        self.assertTrue(billing._preview_shown)
        preview_total = billing.result_vars["total"].get()
        self.assertNotEqual(preview_total, "—")

        billing.generate_bill()
        self._pump()
        bills = self.db.list_bills(room_id=int(room["id"]))
        self.assertEqual(len(bills), 1)
        bill1 = bills[0]
        self.assertEqual(bill1["bill_month"], bill_month_1)
        self.assertEqual(bill1["status"], self.db.BILL_STATUS_UNPAID)
        expected_total = float(bill1["total_amount"])
        # 租金 2000 + 水 10*5 + 电 50*1 + 热水 2*10 + 固定 50 = 2000+50+50+20+50=2170
        self.assertAlmostEqual(expected_total, 2170.0, places=2)

        # 列表汇总与账单一致
        billing.filter_var.set("全部")
        billing.refresh_bill_list()
        self._pump()
        footer = billing.bill_footer_var.get()
        self.assertIn("金额合计", footer)
        self.assertIn(self.app_main.money_text(expected_total), footer)

        # 3) 标记已收（应交日=下次交租日 → 会询问顺延；mock 选是）
        billing.bill_tree.selection_set(str(bill1["id"]))
        billing._update_bill_buttons()
        billing.mark_bill_paid()
        self._pump()
        bill1_now = self.db.get_bill(int(bill1["id"])) or {}
        self.assertEqual(bill1_now["status"], self.db.BILL_STATUS_PAID)
        room_now = self.db.get_room(int(room["id"])) or {}
        # 顺延后下次交租日应为 due_1 + 1 月
        self.assertEqual(
            room_now["next_pay_date"],
            self.app_main.add_one_month(due_1).isoformat(),
        )

        # 4) 首页提醒：已收后不应再出现该笔逾期未收
        self.app.refresh_home()
        self._pump()
        warnings = self.db.get_startup_warnings()
        unpaid_due = [
            b
            for b in (warnings.get("overdue_bills") or [])
            + (warnings.get("due_soon_bills") or [])
            if int(b["id"]) == int(bill1["id"])
        ]
        self.assertEqual(unpaid_due, [])

        # 5) 生成下一期
        billing.bill_month_var.set(bill_month_2)
        billing.due_date_var.set(due_2.isoformat())
        billing.rent_start_var.set(due_2.isoformat())
        billing.rent_end_var.set(rent_end_2.isoformat())
        billing.water_var.set("120")
        billing.electric_var.set("1100")
        billing.hot_water_var.set("25")
        billing._last_synced_bill_month = bill_month_2
        billing.preview_bill()
        billing.generate_bill()
        self._pump()
        bills2 = self.db.list_bills(room_id=int(room["id"]))
        self.assertEqual(len(bills2), 2)
        bill2 = next(b for b in bills2 if b["bill_month"] == bill_month_2)
        self.assertEqual(bill2["status"], self.db.BILL_STATUS_UNPAID)
        # 水 10*5 + 电 50*1 + 热水 3*10 + 租金2000 + 固定50 = 50+50+30+2000+50=2180
        self.assertAlmostEqual(float(bill2["total_amount"]), 2180.0, places=2)

        # 6) 把第二期应交日改到昨天以触发逾期提醒（直接改库模拟）
        yesterday = (today - dt.timedelta(days=1)).isoformat()
        self.db.update_bill(int(bill2["id"]), due_date=yesterday)
        self.app.refresh_home()
        self._pump()
        overdue = self.db.get_overdue_bills(today=today)
        self.assertTrue(any(int(b["id"]) == int(bill2["id"]) for b in overdue))

        # 7) 报表/汇总：列表合计 == sum_money(各账单 total)
        billing.filter_var.set("全部")
        billing.refresh_bill_list()
        self._pump()
        all_bills = self.db.list_bills()
        total = self.db.sum_money(
            [b.get("total_amount") or 0 for b in all_bills],
            field="total_amount",
        )
        self.assertIn(self.app_main.money_text(total), billing.bill_footer_var.get())
        self.assertEqual(len(billing.bill_tree.get_children()), len(all_bills))

        # 8) 有账单的房源不能物理删除，停用后账单仍在
        room_id = int(room["id"])
        with self.assertRaises(ValueError):
            self.db.delete_room(room_id)
        self.assertTrue(self.db.deactivate_room(room_id))
        self.assertEqual(
            (self.db.get_room(room_id) or {}).get("status"),
            self.db.ROOM_STATUS_VACANT,
        )
        self.assertGreaterEqual(len(self.db.list_bills(room_id=room_id)), 1)


def main() -> int:
    if not _GUI_AVAILABLE:
        print(f"跳过 GUI 测试：{_GUI_SKIP_REASON}")
        # 对 Windows/无显示环境返回 0，避免 CI 红灯；用例本身以 skip 计入。
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuiBillingFlowTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    # 全部 skipped 也算通过
    if result.failures or result.errors:
        return 1
    skipped = len(getattr(result, "skipped", []) or [])
    print(
        f"\nGUI 流程测试结束：运行 {result.testsRun} 项，跳过 {skipped} 项"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
