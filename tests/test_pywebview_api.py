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

    def _flex_bill(self):
        rid = db.add_room(room_no="A01", tenant_name="测试", monthly_rent=1500,
                          start_date="2026-12-08", next_pay_date="2026-12-08",
                          status=db.ROOM_STATUS_RENTED)
        data = dict(room_id=rid, bill_month="2026-12", due_date="2026-12-08",
                    custom_period=True, rent_start_date="2026-12-08",
                    rent_end_date="2027-02-10", rent_amount=3150, water_fee=12,
                    save_meter_reading=False, total_amount=1)
        result = self.api.create_bill(data)
        self.assertTrue(result["ok"], result)
        return rid, result["data"]["bill_id"]

    def test_custom_period_edit_and_advance(self):
        rid, bid = self._flex_bill()
        self.assertEqual(db.get_bill(bid)["total_amount"], 3162)
        quote = self.api.preview_rent_period(rid, "2026-12", "2026-12-08", "2027-02-11")["data"]
        self.assertEqual((quote["full_months"], quote["extra_days"]), (2, 4))
        change = dict(rent_start_date="2026-12-08", rent_end_date="2027-02-11", rent_amount=3200)
        self.assertFalse(self.api.update_bill_info(bid, dict(change, rent_amount=1))["ok"])
        self.assertTrue(self.api.update_bill_info(bid, change)["ok"])
        self.assertIn("2027-02-11", self.api.get_wechat_text(bid)["data"])
        result = self.api.record_payment(bid, 3212)
        self.assertEqual(result["data"]["advanced_next_pay_date"], "2027-02-12")
        self.assertFalse(self.api.update_bill_info(bid, {"due_date": "2027-03-01"})["ok"])
        self.assertTrue(self.api.undo_bill_payment(bid)["ok"])
        self.assertEqual(db.get_room(rid)["next_pay_date"], "2026-12-08")

    def test_defer_partial_without_skipping_period(self):
        rid, bid = self._flex_bill()
        self.assertTrue(self.api.record_payment(bid, 100)["ok"])
        db.update_room(rid, next_pay_date="2027-02-11")
        self.assertTrue(self.api.update_bill_info(bid, {"due_date": "2027-03-12"})["ok"])
        bill = db.get_bill(bid)
        self.assertEqual((bill["total_amount"], bill["paid_amount"], bill["rent_end_date"]),
                         (3162, 100, "2027-02-10"))
        self.assertFalse(self.api.update_bill_info(bid, dict(rent_start_date="2026-12-08",
                         rent_end_date="2027-02-11", rent_amount=3200))["ok"])
        self.assertEqual(self.api.record_payment(bid, 3062)["data"]["advanced_next_pay_date"], "")
        self.assertEqual(db.get_room(rid)["next_pay_date"], "2027-02-11")

    def test_period_overlap_does_not_change_due_or_total(self):
        rid, bid = self._flex_bill()
        db.add_bill(rid, "2027-02", rent_amount=1500, rent_start_date="2027-02-11",
                    rent_end_date="2027-03-10")
        result = self.api.update_bill_info(bid, dict(rent_start_date="2026-12-08",
            rent_end_date="2027-02-11", rent_amount=3200, due_date="2027-02-20"))
        self.assertFalse(result["ok"])
        self.assertEqual(db.get_bill(bid)["due_date"], "2026-12-08")
        self.assertEqual(db.get_bill(bid)["total_amount"], 3162)

    def test_quick_undo_only_latest_installment_and_waiver(self):
        from rentmgr.services.payments import list_bill_payments

        rid, bid = self._flex_bill()
        first = self.api.record_payment(bid, 600)["data"]
        second = self.api.record_payment(bid, 2560, 2)["data"]
        self.assertTrue(second["settled"])
        self.assertFalse(self.api.undo_last_collection(first["undo_token"])["ok"])
        self.assertTrue(self.api.undo_last_collection(second["undo_token"])["ok"])
        self.assertFalse(self.api.undo_last_collection(second["undo_token"])["ok"])
        self.assertEqual(db.get_bill(bid), first["bill"])
        self.assertEqual([p["amount"] for p in list_bill_payments(bill_id=bid)], [600])
        self.assertEqual(db.get_room(rid)["next_pay_date"], "2026-12-08")

    def test_quick_undo_refuses_changed_bill(self):
        _, bid = self._flex_bill()
        token = self.api.record_payment(bid, 200)["data"]["undo_token"]
        self.api.update_bill_info(bid, {"due_date": "2027-02-01"})
        self.assertFalse(self.api.undo_last_collection(token)["ok"])
        self.assertEqual(db.get_bill(bid)["paid_amount"], 200)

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

    def test_meter_readings_and_bill_id_order(self) -> None:
        """回归测试：
        1. _enrich_room 必须正确返回上次冷水/热水/电表底数（而不是 None）
        2. create_bill 在 reading_id != bill_id 时必须返回正确的 bill_id 与 reading_id
        """
        r = self.api.create_room(
            {
                "room_no": "401",
                "status": "空置",
                "monthly_rent": 2000,
                "deposit": 2000,
                "water_price": 5.0,
                "hot_water_price": 20.0,
                "electric_price": 1.0,
            }
        )
        self.assertTrue(r["ok"], r)
        rid = r["data"]["id"]

        # 入住会写入第 1 条抄表记录（reading_id=1），此时尚无账单
        mv = self.api.move_in_tenant(
            rid,
            {
                "tenant_name": "赵六",
                "monthly_rent": 2000,
                "deposit": 2000,
                "start_date": "2026-12-01",
                "end_date": "2027-12-01",
                "next_pay_date": "2026-12-10",
                "water": 120.5,
                "hot_water": 30.0,
                "electric": 800.0,
            },
        )
        self.assertTrue(mv["ok"], mv)

        detail = self.api.get_room_detail(rid)
        self.assertTrue(detail["ok"], detail)
        room = detail["data"]["room"]
        self.assertEqual(room["cold_reading"], 120.5)
        self.assertEqual(room["hot_reading"], 30.0)
        self.assertEqual(room["elec_reading"], 800.0)
        self.assertTrue(room["reading_date"])

        # 出账写入第 2 条抄表（reading_id=2）和第 1 张账单（bill_id=1）
        b_res = self.api.create_bill(
            {
                "room_id": rid,
                "bill_month": "2026-12",
                "rent_amount": 2000,
                "water_usage": 10,
                "water_fee": 50,
                "hot_water_usage": 2,
                "hot_water_fee": 40,
                "electric_usage": 100,
                "electric_fee": 100,
                "other_fee": 0,
                "total_amount": 2190,
                "due_date": "2026-12-10",
                "prev_water_reading": 120.5,
                "current_water_reading": 130.5,
                "prev_hot_water_reading": 30.0,
                "current_hot_water_reading": 32.0,
                "prev_electric_reading": 800.0,
                "current_electric_reading": 900.0,
            }
        )
        self.assertTrue(b_res["ok"], b_res)
        self.assertEqual(b_res["data"]["bill_id"], 1)
        self.assertEqual(b_res["data"]["reading_id"], 2)
        self.assertIsNotNone(b_res["data"]["bill"])
        self.assertEqual(b_res["data"]["bill"]["id"], 1)

        # 微信催租文案必须能通过返回的 bill_id 正确获取
        wx = self.api.get_wechat_text(b_res["data"]["bill_id"])
        self.assertTrue(wx["ok"], wx)
        self.assertIn("401", wx["data"])

    def test_payment_overpay_atomic_and_delete_guards(self) -> None:
        """回归测试：
        1. 实收 + 抹零超过尚欠时必须整体拒绝，不留半截已收状态
        2. 空房可删除，有历史账单的房间不可删除；未收账单可删除，已收账单不可删除
        """
        r_empty = self.api.create_room({"room_no": "999", "status": "空置", "monthly_rent": 1000})
        self.assertTrue(r_empty["ok"], r_empty)
        del_ok = self.api.delete_room(r_empty["data"]["id"])
        self.assertTrue(del_ok["ok"], del_ok)

        r = self.api.create_room(
            {
                "room_no": "402",
                "status": "在租",
                "tenant_name": "钱七",
                "monthly_rent": 1000,
                "next_pay_date": "2026-12-10",
            }
        )
        rid = r["data"]["id"]
        b = self.api.create_bill(
            {
                "room_id": rid,
                "bill_month": "2026-12",
                "rent_amount": 1000,
                "total_amount": 1000,
                "due_date": "2026-12-10",
                "save_meter_reading": False,
            }
        )
        bid = b["data"]["bill_id"]

        # 实收 900 + 抹零 200 > 1000，应整体拒绝且账单仍为未收 0
        bad_pay = self.api.record_payment(bid, 900, 200, True, "支付宝")
        self.assertFalse(bad_pay["ok"])
        detail = self.api.get_room_detail(rid)
        self.assertEqual(detail["data"]["bills"][0]["paid_amount"], 0.0)
        self.assertEqual(detail["data"]["bills"][0]["waive_amount"], 0.0)

        # 未收账单可删除
        del_bill = self.api.delete_bill(bid)
        self.assertTrue(del_bill["ok"], del_bill)

        # 删除账单后该房间无历史记录，可删除
        del_room_ok = self.api.delete_room(rid)
        self.assertTrue(del_room_ok["ok"], del_room_ok)

    def test_receipt_signature_and_no_qr_print(self) -> None:
        """收款单应带个人章、电子签名与明细，且不放微信收款码。"""
        import base64

        self.api.save_payee_name("张房东")
        # 1x1 透明 PNG
        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )
        data_uri = "data:image/png;base64," + base64.b64encode(tiny_png).decode("ascii")
        sig_res = self.api.save_signature_data_uri(data_uri)
        self.assertTrue(sig_res["ok"], sig_res)

        prefs = self.api.get_receipt_prefs()
        self.assertTrue(prefs["ok"], prefs)
        self.assertTrue(prefs["data"]["signature_data_uri"].startswith("data:image/png;base64,"))

        r = self.api.create_room(
            {
                "room_no": "501",
                "status": "在租",
                "tenant_name": "李敏",
                "monthly_rent": 2850,
                "next_pay_date": "2026-12-15",
            }
        )
        b = self.api.create_bill(
            {
                "room_id": r["data"]["id"],
                "bill_month": "2026-12",
                "rent_amount": 2850,
                "water_usage": 8,
                "water_fee": 36,
                "total_amount": 2886,
                "due_date": "2026-12-15",
                "prev_water_reading": 80,
                "current_water_reading": 88,
            }
        )
        bid = b["data"]["bill_id"]
        self.api.record_payment(bid, 2886, 0, True, "银行转账")

        out = self.api.export_bill_print(bid)
        self.assertTrue(out["ok"], out)
        html = Path(out["data"]["path"]).read_text(encoding="utf-8")
        self.assertIn("房租与水电收款单", html)
        self.assertIn("电子签名", html)
        self.assertIn("个人收款印章", html)
        self.assertIn("上期 80 → 本期 88", html)
        self.assertNotIn("收款码", html)


if __name__ == "__main__":
    unittest.main()
