"""pywebview API 桥接层集成测试。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import database as db
from rentmgr.api import RentManagerApi


class TestRentManagerApi(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmp.name, "test_rent.db")
        db.init_db()
        self.api = RentManagerApi()

    def tearDown(self) -> None:
        close_fn = getattr(db, "_close_cached_connection", None)
        if callable(close_fn):
            close_fn()
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_full_rent_lifecycle(self) -> None:
        # 1. 新增在租房与空置房
        r1 = self.api.create_room(
            {
                "room_no": "302",
                "status": "在租",
                "tenant_name": "张伟",
                "phone": "13800138001",
                "monthly_rent": 2400,
                "deposit": 2400,
                "water_price": 4.5,
                "hot_water_price": 22,
                "electric_price": 0.85,
                "fixed_fee": 50,
                "next_pay_date": "2026-12-08",
                "end_date": "2026-12-28",
                "pay_cycle": 1,
            }
        )
        self.assertTrue(r1["ok"], r1)
        room302_id = r1["data"]["id"]

        r2 = self.api.create_room(
            {
                "room_no": "305",
                "status": "空置",
                "monthly_rent": 2300,
                "deposit": 2300,
            }
        )
        self.assertTrue(r2["ok"], r2)
        room305_id = r2["data"]["id"]

        # 2. 抄表出账（含换表合并）
        bill_res = self.api.create_bill(
            {
                "room_id": room302_id,
                "bill_month": "2026-12",
                "rent_amount": 2400,
                "water_usage": 10,
                "water_fee": 45,
                "hot_water_usage": 2,
                "hot_water_fee": 44,
                "electric_usage": 100,
                "electric_fee": 85,
                "other_fee": 50,
                "total_amount": 2624,
                "due_date": "2026-12-08",
                "prev_water_reading": 100,
                "current_water_reading": 110,
                "prev_hot_water_reading": 20,
                "current_hot_water_reading": 22,
                "prev_electric_reading": 500,
                "current_electric_reading": 40,
                "meter_replacement": {
                    "electric_replaced": True,
                    "electric_old_final": 560,
                    "electric_new_start": 0,
                },
            }
        )
        self.assertTrue(bill_res["ok"], bill_res)
        bill_id = bill_res["data"]["bill_id"]

        # 3. 首页待办应包含 302 欠款
        dash = self.api.get_dashboard("2026-12")
        self.assertTrue(dash["ok"], dash)
        self.assertEqual(dash["data"]["kpis"]["unpaid_count"], 1)
        self.assertEqual(dash["data"]["kpis"]["occupied_count"], 1)
        self.assertEqual(dash["data"]["kpis"]["vacant_count"], 1)

        # 4. 部分收款 + 抹零结清 + 顺延交租日
        pay1 = self.api.record_payment(bill_id, 1000, 0, True)
        self.assertTrue(pay1["ok"], pay1)
        self.assertFalse(pay1["data"]["settled"])

        pay2 = self.api.record_payment(bill_id, 1620, 4, True)
        self.assertTrue(pay2["ok"], pay2)
        self.assertTrue(pay2["data"]["settled"])
        self.assertEqual(pay2["data"]["advanced_next_pay_date"], "2027-01-08")

        # 5. 撤回收款后恢复未收，交租日回退
        undo = self.api.undo_bill_payment(bill_id)
        self.assertTrue(undo["ok"], undo)
        detail = self.api.get_room_detail(room302_id)
        self.assertTrue(detail["ok"], detail)
        self.assertEqual(detail["data"]["room"]["next_pay_date"], "2026-12-08")

        # 6. 续签
        ren = self.api.renew_room(room302_id, 12)
        self.assertTrue(ren["ok"], ren)
        self.assertEqual(ren["data"]["end_date"], "2027-12-28")

        # 7. 空置房入住 + 批量出账（跳过已出账的 302）
        move_in = self.api.move_in_tenant(
            room305_id,
            {
                "tenant_name": "周明",
                "phone": "13900001111",
                "monthly_rent": 2300,
                "deposit": 2300,
                "start_date": "2026-12-01",
                "end_date": "2027-12-01",
                "next_pay_date": "2026-12-15",
                "water": 50,
                "electric": 500,
            },
        )
        self.assertTrue(move_in["ok"], move_in)

        batch = self.api.batch_create_bills("2026-12")
        self.assertTrue(batch["ok"], batch)
        self.assertEqual(batch["data"]["created_count"], 1)

        # 8. 支出与账本
        exp = self.api.add_expense(
            {"expense_date": "2026-12-10", "amount": 120, "category": "维修", "note": "修水龙头"}
        )
        self.assertTrue(exp["ok"], exp)
        ledger = self.api.get_ledger(2026, "2026-12")
        self.assertTrue(ledger["ok"], ledger)
        self.assertEqual(ledger["data"]["month_kpis"]["expenses"], 120.0)
        self.assertEqual(len(ledger["data"]["monthly_history"]), 6)

        # 9. 退租结算（租期 2026-12-08 至 2027-01-07 之后退租）
        chk = self.api.checkout_room(
            room302_id,
            {"checkout_date": "2027-01-12", "deduction_amount": 150, "deduction_note": "保洁"},
        )
        self.assertTrue(chk["ok"], chk)
        room_after = self.api.get_room_detail(room302_id)
        self.assertEqual(room_after["data"]["room"]["status"], "空置")
        self.assertGreaterEqual(len(room_after["data"]["bills"]), 1)

        # 10. 备份导出
        bak_path = Path(self._tmp.name) / "manual_backup.db"
        bak_res = self.api.export_backup(str(bak_path))
        self.assertTrue(bak_res["ok"], bak_res)
        self.assertTrue(bak_path.is_file())


if __name__ == "__main__":
    unittest.main()
