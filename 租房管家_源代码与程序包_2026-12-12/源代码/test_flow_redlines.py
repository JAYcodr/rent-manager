"""第二轮业务流程红线复现测试（先复现再修）。

覆盖：
1. 补收旧账时误从当前 next_pay_date 再顺延一个月（漏周期）
2. 修改/补录抄表允许读数回退 → 下期水电多收
3. create_bill_with_optional_reading 在空 reading_date 时回退未来结算日污染底数

运行：python3 test_flow_redlines.py
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import traceback
import unittest

import database as db
import main as app_main


class FlowRedlineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="rent_flow_")
        self._original_db = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db
        self._tmpdir.cleanup()

    def test_mark_paid_old_bill_must_not_skip_next_pay_month(self) -> None:
        """补收旧账确认顺延时，不得把已对准的下次交租日再推一个月。"""
        room_id = db.add_room(
            "FLOW-R1",
            tenant_name="旧账用例",
            monthly_rent=2000,
            next_pay_date="2026-03-05",
            start_date="2025-12-01",
        )
        bill_id = db.add_bill(
            room_id,
            "2025-12",
            rent_amount=2000,
            due_date="2025-12-05",
            rent_start_date="2025-12-05",
            rent_end_date="2026-01-04",
        )
        db.mark_bill_paid(bill_id, "2026-03-01")
        room = db.get_room(room_id) or {}
        existing_next = str(room.get("next_pay_date") or "")
        due = "2025-12-05"

        self.assertFalse(
            app_main.should_offer_next_pay_advance(due, existing_next),
            "旧账应交日早于当前下次交租日时不应建议顺延",
        )
        self.assertTrue(
            app_main.should_offer_next_pay_advance("2026-03-05", "2026-03-05")
        )
        self.assertTrue(app_main.should_offer_next_pay_advance("2026-03-05", ""))
        self.assertFalse(app_main.should_offer_next_pay_advance("", "2026-03-05"))
        # 修复后房源交租日必须保持 3 月（未误顺延）
        self.assertEqual(existing_next, "2026-03-05")

    def test_meter_edit_cannot_rollback_latest_reading(self) -> None:
        """编辑最新抄表把读数改低，会导致下期按污染底数多收。"""
        room_id = db.add_room(
            "FLOW-R2",
            monthly_rent=1000,
            water_price=5,
            next_pay_date="2026-02-01",
        )
        db.add_meter_reading(room_id, "2026-01-01", water_reading=100)
        reading_id = db.add_meter_reading(
            room_id, "2026-02-01", water_reading=120
        )
        with self.assertRaises(ValueError):
            db.update_meter_reading(reading_id, water_reading=110)
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 120.0)
        # 若未拦截，130-110=20 吨 → 多收 50 元；正确为 10 吨 / 50 元
        usage = 130.0 - float(latest["water"]["reading"])
        self.assertAlmostEqual(usage, 10.0, places=2)
        self.assertAlmostEqual(db.calc_utility_fee(usage, 5), 50.0, places=2)

    def test_meter_add_cannot_insert_lower_than_previous(self) -> None:
        room_id = db.add_room(
            "FLOW-R2B",
            monthly_rent=1000,
            water_price=5,
            next_pay_date="2026-02-01",
        )
        db.add_meter_reading(room_id, "2026-01-01", water_reading=200)
        with self.assertRaises(ValueError):
            db.add_meter_reading(room_id, "2026-02-01", water_reading=150)
        latest = db.get_latest_utility_readings(room_id)
        self.assertEqual(latest["water"]["reading"], 200.0)

    def test_create_bill_reading_date_must_not_use_future_rent_end(self) -> None:
        """空 reading_date 不得回退到未来结算结束日写入抄表。"""
        room_id = db.add_room(
            "FLOW-R3",
            monthly_rent=1000,
            water_price=5,
            next_pay_date="2026-03-15",
        )
        db.add_meter_reading(room_id, "2026-03-15", water_reading=125)
        today = dt.date.today().isoformat()
        future_end = "2099-04-30"
        reading_id, _bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-03",
            rent_amount=1000,
            water_usage=0,
            water_fee=0,
            due_date="2026-03-15",
            reading_date="",
            current_water_reading=125,
            rent_start_date="2026-03-15",
            rent_end_date=future_end,
            save_meter_reading=True,
        )
        self.assertIsNotNone(reading_id)
        row = db.get_meter_reading(int(reading_id)) or {}
        self.assertEqual(row.get("record_date"), today)
        self.assertNotEqual(row.get("record_date"), future_end)
        latest = db.get_latest_utility_readings(room_id)
        # 今日抄表与 03-15 同读数时，最新仍为 125，不可被未来日 更早假底数压过
        self.assertEqual(latest["water"]["reading"], 125.0)

    def test_create_bill_rejects_explicit_future_reading_date(self) -> None:
        room_id = db.add_room(
            "FLOW-R3B",
            monthly_rent=1000,
            next_pay_date="2026-03-15",
        )
        with self.assertRaises(ValueError):
            db.create_bill_with_optional_reading(
                room_id=room_id,
                bill_month="2026-03",
                rent_amount=1000,
                due_date="2026-03-15",
                reading_date="2099-04-30",
                current_water_reading=110,
                rent_start_date="2026-03-15",
                rent_end_date="2099-04-30",
                save_meter_reading=True,
            )


def main() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FlowRedlineTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        return 1
    print(f"\n流程红线测试全部通过：{result.testsRun} 项")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
