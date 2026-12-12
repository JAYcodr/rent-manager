"""2026-12-12 代码审查全部关键缺陷的回归测试套件（P0/P1/P2/P3）。"""

from __future__ import annotations

import concurrent.futures
import csv
import datetime as dt
import os
import sqlite3
import tempfile
import unittest

import database as db
import exporter
from rentmgr.api.bridge import RentManagerApi
from rentmgr.domain.rent import add_months
from rentmgr.services.payments import collected_amount_for_period


class Review20261212Regressions(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="rent_rev2026_")
        self._old_db = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmp.name, "rent.db")
        db.init_db()
        self.api = RentManagerApi()

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db
        self._tmp.cleanup()

    # ── P0-1：29/30/31 号交租跨短月 12 个月连续出账无重叠无缺口 ──
    def test_p0_1_pay_day_29_30_31_twelve_months_continuous_billing(self) -> None:
        for pay_day in (29, 30, 31):
            room_id = db.add_room(
                room_no=f"D-{pay_day}",
                tenant_name=f"客{pay_day}",
                monthly_rent=2000,
                start_date=f"2027-01-{pay_day:02d}",
                next_pay_date=f"2027-01-{pay_day:02d}",
                status=db.ROOM_STATUS_RENTED,
            )
            for m in range(1, 13):
                ym = f"2027-{m:02d}"
                res = db.batch_create_bills(ym, [{"room_id": room_id}])
                self.assertEqual(len(res["done"]), 1, f"pay_day={pay_day} month={ym} failed: {res}")
            bills = sorted(db.list_bills(room_id=room_id), key=lambda b: b["bill_month"])
            self.assertEqual(len(bills), 12)
            for idx in range(len(bills) - 1):
                cur_end = dt.date.fromisoformat(bills[idx]["rent_end_date"])
                nxt_start = dt.date.fromisoformat(bills[idx + 1]["rent_start_date"])
                self.assertEqual(nxt_start, cur_end + dt.timedelta(days=1))
                self.assertAlmostEqual(float(bills[idx]["rent_amount"]), 2000.0, places=2)

        # anchor_day 防止 31→28→28 永久漂移
        d1 = add_months(dt.date(2027, 1, 31), 1, anchor_day=31)
        self.assertEqual(d1, dt.date(2027, 2, 28))
        d2 = add_months(d1, 1, anchor_day=31)
        self.assertEqual(d2, dt.date(2027, 3, 31))

    # ── P0-2：批量出账并发双击绝不重复建单 ──
    def test_p0_2_concurrent_batch_create_bills_no_duplicates(self) -> None:
        for no in ("701", "702", "703"):
            db.add_room(
                room_no=no,
                tenant_name=f"租客{no}",
                monthly_rent=2000,
                start_date="2026-01-05",
                next_pay_date="2026-12-05",
                status=db.ROOM_STATUS_RENTED,
            )
        for idx in range(1, 10):
            ym = f"2026-{idx:02d}"
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(self.api.batch_create_bills, ym)
                f2 = pool.submit(self.api.batch_create_bills, ym)
                r1 = f1.result()
                r2 = f2.result()
            self.assertTrue(r1["ok"] and r2["ok"])
            month_bills = db.list_bills(bill_month=ym)
            self.assertEqual(len(month_bills), 3, f"month {ym} got {len(month_bills)} bills")

    # ── P0-3 & P0-4：退租不串上一任租客账期与未结欠款 ──
    def test_p0_3_and_p0_4_checkout_isolated_from_previous_tenant(self) -> None:
        room_id = db.add_room(
            room_no="串-1",
            tenant_name="上任租客",
            monthly_rent=1000,
            deposit=1000,
            start_date="2026-01-05",
            status=db.ROOM_STATUS_RENTED,
        )
        # 上任有一张到 2026-02-04 且未收 600 的账单
        db.add_bill(
            room_id,
            "2026-01",
            rent_amount=600,
            due_date="2026-01-05",
            rent_start_date="2026-01-05",
            rent_end_date="2026-02-04",
            tenant_name="上任租客",
        )
        # 直接改空置模拟上任留欠款离开，再新租客 02-20 入住
        db.update_room(room_id, status=db.ROOM_STATUS_VACANT)
        db.move_in_tenant(
            room_id,
            "现任租客",
            monthly_rent=1000,
            deposit=1000,
            start_date="2026-02-20",
        )
        preview = db.preview_checkout(room_id, "2026-03-10")
        # 末期起点应从 2026-02-20 起算，而非 2026-02-05
        self.assertEqual(preview["rent_start"], "2026-02-20")
        # 未结不应含上一任的 600
        expected_rent = db.calculate_period_rent(1000, "2026-02-20", "2026-03-10")["rent_amount"]
        self.assertAlmostEqual(preview["rent_amount"], expected_rent, places=2)
        self.assertAlmostEqual(preview["unpaid_amount"], expected_rent, places=2)
        self.assertAlmostEqual(preview["refund_amount"], round(1000 - expected_rent, 2), places=2)

    # ── P0-5：缺起租日且无历史账期拒绝自动算 1 天房租 ──
    def test_p0_5_checkout_rejects_missing_start_date(self) -> None:
        room_id = db.add_room(
            room_no="无日-1",
            tenant_name="无起租日客",
            monthly_rent=2000,
            deposit=2000,
            start_date="",
            status=db.ROOM_STATUS_RENTED,
        )
        with self.assertRaises(ValueError):
            db.preview_checkout(room_id, "2026-06-15")

    # ── 安装版前置：通知配置、状态、界面偏好必须写数据目录（程序目录只读） ──
    def test_settings_files_written_to_data_dir(self) -> None:
        import notifier
        from rentmgr.services import ui_prefs

        old_config, old_state = notifier.CONFIG_PATH, notifier.STATE_PATH
        notifier.CONFIG_PATH = None
        notifier.STATE_PATH = None
        try:
            config_path = notifier.save_config({"enabled": False})
            state_path = notifier.save_state({})
            ui_prefs.save_ui_prefs({"font_size": "lg"})
        finally:
            notifier.CONFIG_PATH, notifier.STATE_PATH = old_config, old_state
        self.assertTrue(config_path.startswith(self._tmp.name), config_path)
        self.assertTrue(state_path.startswith(self._tmp.name), state_path)
        self.assertTrue(
            os.path.exists(os.path.join(self._tmp.name, "ui_prefs.json"))
        )

    # ── P0-7：固定杂费每张账单只收一次，手工出账与批量口径一致 ──
    def test_p0_7_fixed_fee_charged_once_per_bill(self) -> None:
        room_a = db.add_room(
            "季-A", tenant_name="甲", monthly_rent=1000, fixed_fee=50, pay_cycle=3,
            start_date="2026-01-05", next_pay_date="2026-01-05",
            status=db.ROOM_STATUS_RENTED,
        )
        room_b = db.add_room(
            "季-B", tenant_name="乙", monthly_rent=1000, fixed_fee=50, pay_cycle=3,
            start_date="2026-01-05", next_pay_date="2026-01-05",
            status=db.ROOM_STATUS_RENTED,
        )
        res = db.batch_create_bills("2026-01", [{"room_id": room_a}])
        self.assertEqual(len(res["done"]), 1, res)
        resp = self.api.create_bill(
            {
                "room_id": room_b,
                "bill_month": "2026-01",
                "rent_amount": 3000,
                "other_fee": 50,
                "total_amount": 3050,
                "save_meter_reading": False,
            }
        )
        self.assertTrue(resp["ok"], resp)
        a = db.list_bills(room_id=room_a)[0]
        b = db.list_bills(room_id=room_b)[0]
        self.assertAlmostEqual(a["other_fee"], 50.0, places=2)
        self.assertAlmostEqual(b["other_fee"], 50.0, places=2)
        self.assertAlmostEqual(a["total_amount"], b["total_amount"], places=2)

    # ── P0-6 & P1-8：数据安全链 ──
    def test_p0_6_data_safety_chain(self) -> None:
        db.add_room(room_no="安-1", tenant_name="业主", monthly_rent=1500, start_date="2026-01-01")
        bak = db.rotate_shutdown_backups(db.DB_PATH)
        self.assertIsNotNone(bak)
        assert bak is not None

        # (a) 主库丢失且同目录有含数据备份 → init_db 拒绝静默建空库
        os.remove(db.DB_PATH)
        with self.assertRaises(db.DatabaseIntegrityError):
            db.init_db(db.DB_PATH)
        self.assertFalse(os.path.exists(db.DB_PATH))

        # 恢复主库后测试 (b)：清空主库数据后多次关闭轮转，不挤掉有数据的自动备份
        conn = sqlite3.connect(db.DB_PATH)
        conn.close()
        os.remove(db.DB_PATH)
        db.restore_database_from_backup(bak, db.DB_PATH)
        with db.get_connection(db.DB_PATH) as conn:
            conn.execute("DELETE FROM rooms")
        for _ in range(10):
            res = db.rotate_shutdown_backups(db.DB_PATH)
            self.assertIsNone(res)
        self.assertTrue(os.path.isfile(bak))

        # (c)(d) 0 字节文件与无业务表空 SQLite 均被恢复校验拒绝
        zero_bak = os.path.join(self._tmp.name, "zero.bak")
        with open(zero_bak, "wb") as f:
            pass
        with self.assertRaises(db.DatabaseIntegrityError):
            db.restore_database_from_backup(zero_bak, db.DB_PATH)

        empty_sqlite = os.path.join(self._tmp.name, "empty.db")
        c = sqlite3.connect(empty_sqlite)
        c.close()
        with self.assertRaises(db.DatabaseIntegrityError):
            db.restore_database_from_backup(empty_sqlite, db.DB_PATH)

    # ── P1-1：跨年分次收款不回溯改写往年报表 ──
    def test_p1_1_cross_year_partial_payments_ledger(self) -> None:
        room_id = db.add_room(room_no="跨-1", tenant_name="跨年客", monthly_rent=1000, start_date="2025-12-01")
        bill_id = db.add_bill(room_id, "2025-12", rent_amount=1000, due_date="2025-12-05")
        db.record_bill_payment(bill_id, 400, paid_date="2025-12-20", payment_method="微信")
        db.record_bill_payment(bill_id, 600, paid_date="2026-01-10", payment_method="银行转账")
        s2025 = db.year_summary(2025)
        s2026 = db.year_summary(2026)
        self.assertAlmostEqual(s2025["collected"], 400.0, places=2)
        self.assertAlmostEqual(s2026["collected"], 600.0, places=2)
        # P1-14：银行转账规范化为「转账」
        bill = db.get_bill(bill_id) or {}
        self.assertEqual(bill["payment_method"], "转账")

    # ── P1-2：押金抵扣后账单结清，不再欠收 ──
    def test_p1_2_deposit_offset_settles_bills(self) -> None:
        room_id = db.add_room(
            room_no="押-1",
            tenant_name="押客",
            monthly_rent=1000,
            deposit=1000,
            start_date="2026-01-01",
            status=db.ROOM_STATUS_RENTED,
        )
        bill_id = db.add_bill(
            room_id,
            "2026-01",
            rent_amount=1000,
            due_date="2026-01-05",
            rent_start_date="2026-01-01",
            rent_end_date="2026-01-31",
        )
        res = db.checkout_room(room_id, "2026-01-31")
        self.assertAlmostEqual(res["refund_amount"], 0.0, places=2)
        bill = db.get_bill(bill_id) or {}
        self.assertEqual(bill["status"], db.BILL_STATUS_PAID)
        self.assertAlmostEqual(db.bill_outstanding(bill), 0.0, places=2)
        self.assertEqual(bill["payment_method"], "押金抵扣")
        # 押金抵扣是负债冲抵，不是当期现金收入，不得计入「已收」
        self.assertAlmostEqual(collected_amount_for_period("2026-01"), 0.0, places=2)

    # ── P1-3 & P1-4：新增房间单价 0 保留 + 初始水电底数写入 ──
    def test_p1_3_and_p1_4_zero_price_and_initial_readings(self) -> None:
        resp = self.api.create_room(
            {
                "room_no": "零-1",
                "tenant_name": "包水电客",
                "monthly_rent": 1800,
                "water_price": 0,
                "electric_price": 0,
                "hot_water_price": 0,
                "start_date": "2026-01-01",
                "init_water": 120.5,
                "init_electric": 800,
                "init_hot_water": 35,
            }
        )
        self.assertTrue(resp["ok"])
        room = resp["data"]
        self.assertEqual(float(room["water_price"]), 0.0)
        self.assertEqual(float(room["electric_price"]), 0.0)
        self.assertEqual(float(room["hot_water_price"]), 0.0)
        latest = db.get_latest_utility_readings(int(room["id"]))
        self.assertEqual(latest["water"]["reading"], 120.5)
        self.assertEqual(latest["electric"]["reading"], 800.0)
        self.assertEqual(latest["hot_water"]["reading"], 35.0)

    # ── P1-5：本月房租已出账但退租填水电读数不丢失 ──
    def test_p1_5_checkout_utility_only_when_rent_already_billed(self) -> None:
        room_id = db.add_room(
            room_no="水-1",
            tenant_name="水客",
            monthly_rent=1000,
            deposit=1000,
            water_price=5,
            start_date="2026-01-01",
            status=db.ROOM_STATUS_RENTED,
        )
        db.add_meter_reading(room_id, "2026-01-01", 10, 100, "底数")
        db.add_bill(
            room_id,
            "2026-01",
            rent_amount=1000,
            due_date="2026-01-05",
            status=db.BILL_STATUS_PAID,
            paid_date="2026-01-05",
            rent_start_date="2026-01-01",
            rent_end_date="2026-01-31",
        )
        res = db.checkout_room(room_id, "2026-01-20", water=15)
        self.assertFalse(res["create_final"])
        self.assertAlmostEqual(res["water_fee"], 25.0, places=2)
        self.assertAlmostEqual(res["refund_amount"], 975.0, places=2)
        self.assertIsNotNone(res["final_bill_id"])
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 15.0)

    # ── P1-6：补收旧账不顺延下次交租日 ──
    def test_p1_6_old_bill_payment_does_not_advance_next_pay_date(self) -> None:
        room_id = db.add_room(
            room_no="旧-1",
            tenant_name="旧账客",
            monthly_rent=1000,
            start_date="2026-08-05",
            next_pay_date="2026-12-05",
            status=db.ROOM_STATUS_RENTED,
        )
        old_bill_id = db.add_bill(room_id, "2026-08", rent_amount=1000, due_date="2026-08-05")
        resp = self.api.record_payment(old_bill_id, 1000, 0, True, "微信")
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["data"]["advanced_next_pay_date"], "")
        room = db.get_room(room_id) or {}
        self.assertEqual(room["next_pay_date"], "2026-12-05")

    # ── P1-9：备份列表列出自动备份 .bak ──
    def test_p1_9_backup_info_lists_auto_bak_files(self) -> None:
        db.add_room(room_no="备-1", monthly_rent=1000)
        db.rotate_shutdown_backups(db.DB_PATH)
        resp = self.api.get_backup_info()
        self.assertTrue(resp["ok"])
        names = [item["name"] for item in resp["data"]["recent_backups"]]
        self.assertTrue(any(".auto-" in n and n.endswith(".bak") for n in names), names)

    # ── P1-12：旧版 exe 误写已收但 paid_amount=0 自动修复 ──
    def test_p1_12_repair_paid_amount_zero_on_init(self) -> None:
        room_id = db.add_room(room_no="修-1", monthly_rent=1200)
        bill_id = db.add_bill(room_id, "2026-05", rent_amount=1200)
        with db.get_connection(db.DB_PATH) as conn:
            conn.execute("UPDATE bills SET status = '已收', paid_amount = 0 WHERE id = ?", (bill_id,))
        db.init_db(db.DB_PATH)
        bill = db.get_bill(bill_id) or {}
        self.assertAlmostEqual(float(bill["paid_amount"]), 1200.0, places=2)
        self.assertAlmostEqual(db.bill_outstanding(bill), 0.0, places=2)

    # ── P1-13：收款并发双击绝不丢更新 ──
    def test_p1_13_concurrent_payment_no_lost_update(self) -> None:
        room_id = db.add_room(room_no="并-1", monthly_rent=1200)
        bill_id = db.add_bill(room_id, "2026-10", rent_amount=1200)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(db.record_bill_payment, bill_id, 600, "2026-10-05", "微信")
            f2 = pool.submit(db.record_bill_payment, bill_id, 600, "2026-10-05", "支付宝")
            f1.result()
            f2.result()
        bill = db.get_bill(bill_id) or {}
        self.assertAlmostEqual(float(bill["paid_amount"]), 1200.0, places=2)
        self.assertEqual(bill["status"], db.BILL_STATUS_PAID)

    # ── P2-1, P2-8, P2-9, P2-17, P2-18, P2-20, P3-3 ──
    def test_p2_and_p3_regressions(self) -> None:
        room_id = db.add_room(
            room_no="综-1",
            tenant_name="综合客",
            monthly_rent=2000,
            deposit=2000,
            pay_cycle=3,
            start_date="2025-12-01",
            next_pay_date="2026-03-01",
            status=db.ROOM_STATUS_RENTED,
        )
        # P2-8：在租房间禁止直接编辑改为空置
        res_vac = self.api.update_room_info(room_id, {"status": db.ROOM_STATUS_VACANT})
        self.assertFalse(res_vac["ok"])

        # P2-1 & P2-17：导出 CSV 不报错且含已收/抹零/收款方式三列
        bill_id = db.add_bill(room_id, "2026-12", rent_amount=2000, due_date="2026-12-01")
        db.record_bill_payment(bill_id, 1500, paid_date="2026-12-02", payment_method="微信")
        db.waive_bill_amount(bill_id, 50)
        csv_resp = self.api.export_bills_excel("2026-12")
        self.assertTrue(csv_resp["ok"])
        with open(csv_resp["data"]["path"], "r", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertIn("已收金额", rows[0])
        self.assertIn("抹零金额", rows[0])
        self.assertIn("收款方式", rows[0])

        # P2-9：账本切年 2025 时 current_month 锚定 2025-12
        led_resp = self.api.get_ledger(2025)
        self.assertTrue(led_resp["ok"])
        self.assertEqual(led_resp["data"]["current_month"], "2025-12")
        self.assertTrue(all(x["month"].startswith("2025-") for x in led_resp["data"]["monthly_history"]))

        # P2-18：ICS 季付金额乘付款周期 (2000 * 3 = 6000)
        ics_path = exporter.export_room_ics(room_id, export_dir=self._tmp.name)
        with open(ics_path, "r", encoding="utf-8") as f:
            ics_text = f.read()
        self.assertIn("应交6000元", ics_text)

        # P2-20：仅有支出记录的空房不能删除
        exp_room = db.add_room(room_no="支-1", monthly_rent=1000, status=db.ROOM_STATUS_VACANT)
        db.add_expense(expense_date="2026-12-01", amount=100, category="维修", room_id=exp_room, note="修门锁")
        with self.assertRaises(ValueError):
            db.delete_room(exp_room)

        # P3-3：同日两次导出退租结算单不互相覆盖
        payload = {
            "room": {"room_no": "综-1", "tenant_name": "综合客"},
            "checkout_date": "2026-12-12",
            "deposit": 2000,
            "unpaid_amount": 0,
            "deduction_amount": 0,
            "deduction_note": "",
            "refund_amount": 2000,
        }
        p1 = exporter.export_settlement_html(payload)
        p2 = exporter.export_settlement_html(payload)
        self.assertNotEqual(p1, p2)
        self.assertTrue(os.path.isfile(p1) and os.path.isfile(p2))


if __name__ == "__main__":
    unittest.main()
