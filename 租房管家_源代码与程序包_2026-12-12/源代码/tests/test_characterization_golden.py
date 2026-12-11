"""金标准特征化测试：固定输入跑账单/汇总/提醒/迁移，JSON 夹具逐字节对比。

设计目标
--------
* 阶段 A 只新增本测试与夹具，不改 database.py / main.py 等业务源码。
* 覆盖现有 test_billing_safety 未快照化的「整条链路」输出（出账明细、
  启动预警结构、通知正文、V2→V4 迁移金额指纹）。
* 重构后若行为漂移，此处应失败；有意改行为时用 --update-golden 重写夹具。

运行（在「源代码」目录）::

    python tests/test_characterization_golden.py
    python tests/test_characterization_golden.py --update-golden
"""

from __future__ import annotations

import datetime as dt
import gc
import os
import sqlite3
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

# 允许从「源代码」根目录或 tests/ 子目录直接运行。
_SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(_SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(_SOURCE_ROOT))

import database as db  # noqa: E402
import notifier  # noqa: E402

from tests.golden_utils import assert_golden_bytes, canonical_json, money_str  # noqa: E402

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
UPDATE_GOLDEN = "--update-golden" in sys.argv

# 全套场景使用的「假今天」，避免随真实日期漂移。
FIXED_TODAY = dt.date(2026, 12, 12)


def _row_public(row: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {key: row.get(key) for key in keys}


def _write_or_compare(name: str, payload: Any) -> None:
    GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    path = GOLDEN_DIR / name
    actual = canonical_json(payload)
    if UPDATE_GOLDEN:
        path.write_text(actual, encoding="utf-8")
        print(f"[update-golden] wrote {path.name}")
        return
    if not path.is_file():
        raise AssertionError(
            f"缺少金标准夹具：{path}。若确认为当前行为，请运行："
            "python tests/test_characterization_golden.py --update-golden"
        )
    expected = path.read_text(encoding="utf-8")
    assert_golden_bytes(actual, expected, name)


class CharacterizationGoldenTests(unittest.TestCase):
    """对关键业务输出做金标准快照。"""

    def setUp(self) -> None:
        # Windows：sqlite 句柄偶发延迟释放，清理时 WinError 32；与 database 自检一致。
        self._tmpdir = tempfile.TemporaryDirectory(
            prefix="rent_golden_",
            ignore_cleanup_errors=True,
        )
        self._original_db = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmpdir.name, db.DB_FILENAME)
        # #6 红线：抄表日不得晚于「今天」。夹具日历钉在 FIXED_TODAY，
        # 必须同步钉死 _today_iso，否则随机器日期漂移（非业务输出变化）。
        self._today_patch = mock.patch.object(
            db, "_today_iso", return_value=FIXED_TODAY.isoformat()
        )
        self._today_patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._today_patch.stop()
        db.DB_PATH = self._original_db
        gc.collect()
        self._tmpdir.cleanup()

    def test_period_rent_matrix_snapshot(self) -> None:
        """租金周期矩阵：月末/闰年/跨年/零头天 — 补齐为可逐字节对比的表。"""
        cases = [
            ("month_end_non_leap", 1200, "2026-01-31", "2026-02-28"),
            ("month_end_leap", 1200, "2024-01-31", "2024-02-29"),
            ("april_30", 1200, "2026-04-30", "2026-05-29"),
            ("cross_year", 1800, "2025-12-15", "2026-01-14"),
            ("partial_half_month", 1200, "2026-12-01", "2026-12-15"),
            ("full_plus_days", 2000, "2026-01-15", "2026-03-20"),
            ("single_day", 900, "2026-06-01", "2026-06-01"),
        ]
        rows = []
        for label, rent, start, end in cases:
            result = db.calculate_period_rent(rent, start, end)
            rows.append(
                {
                    "label": label,
                    "monthly_rent": money_str(rent),
                    "start": start,
                    "end": end,
                    "rent_amount": money_str(result["rent_amount"]),
                    "full_months": result["full_months"],
                    "extra_days": result["extra_days"],
                    "total_days": result["total_days"],
                    "calc_note": result["calc_note"],
                }
            )
        align = {
            "dec_15": db.align_pay_day_to_month("2026-12", 15),
            "jan_15": db.align_pay_day_to_month("2027-01", 15),
            "feb_31_clamp": db.align_pay_day_to_month("2026-02", 31),
            "default_period_dec": list(
                db.default_rent_period_for_pay_day("2026-12", 15)
            ),
            "default_period_jan": list(
                db.default_rent_period_for_pay_day("2027-01", 15)
            ),
        }
        _write_or_compare(
            "period_rent_matrix.json",
            {"cases": rows, "align_pay_day": align},
        )

    def test_utility_and_sum_money_snapshot(self) -> None:
        """水电费与汇总：与 Decimal ROUND_HALF_UP 规则对齐的固定表。"""
        fee_cases = [
            ("zero_usage", 0, 5),
            ("zero_price", 100, 0),
            ("tiny_price_rounds_down", 3, "0.001"),
            ("half_up_critical", 2, "0.005"),
            ("repeat_333", 3, "0.333"),
            ("multi_decimal", 10, "1.2345"),
            ("large_usage", 100000, "1.23"),
        ]
        fees = [
            {
                "label": label,
                "usage": usage,
                "price": price,
                "fee": money_str(db.calc_utility_fee(usage, price)),
            }
            for label, usage, price in fee_cases
        ]
        payload = {
            "utility_fees": fees,
            "sum_0_1_x1000": money_str(db.sum_money([0.1] * 1000)),
            "sum_0_01_x1000": money_str(db.sum_money([0.01] * 1000)),
            "bill_total": money_str(
                db._bill_total(1000, 0.1, 0.1, 0.1, hot_water_fee=0.1)
            ),
            "quantize": {
                "0.005": money_str(db.quantize_money("0.005")),
                "1.234": money_str(db.quantize_money("1.234")),
                "1.235": money_str(db.quantize_money("1.235")),
            },
            "format_money_1000_40": db.format_money(1000.4),
        }
        _write_or_compare("utility_and_sum_money.json", payload)

    def test_bill_generation_and_totals_snapshot(self) -> None:
        """完整出账链路：抄表底数 → 用量计费 → 同事务出账 → 账单字段快照。"""
        room_id = db.add_room(
            "G-101",
            tenant_name="金标准甲",
            phone="13800001111",
            monthly_rent=1500,
            deposit=1500,
            water_price=3.5,
            electric_price=1.2,
            hot_water_price=8,
            fixed_fee=50,
            start_date="2026-01-01",
            end_date="2027-12-31",
            next_pay_date="2026-12-15",
            status=db.ROOM_STATUS_RENTED,
        )
        db.add_meter_reading(
            room_id,
            "2026-11-15",
            water_reading=100,
            electric_reading=200,
            hot_water_reading=30,
            notes="上期底数",
        )
        prev = db.get_latest_utility_readings(room_id)
        cur_water, cur_elec, cur_hot = 112.5, 260, 35
        water_usage = round(cur_water - float(prev["water"]["reading"]), 2)
        elec_usage = round(cur_elec - float(prev["electric"]["reading"]), 2)
        hot_usage = round(cur_hot - float(prev["hot_water"]["reading"]), 2)
        room = db.get_room(room_id) or {}
        water_fee = db.calc_utility_fee(water_usage, room["water_price"])
        electric_fee = db.calc_utility_fee(elec_usage, room["electric_price"])
        hot_fee = db.calc_utility_fee(hot_usage, room["hot_water_price"])
        period = db.calculate_period_rent(
            room["monthly_rent"], "2026-12-15", "2027-01-14"
        )
        other_fee = float(room["fixed_fee"])
        reading_id, bill_id = db.create_bill_with_optional_reading(
            room_id=room_id,
            bill_month="2026-12",
            rent_amount=period["rent_amount"],
            water_usage=water_usage,
            water_fee=water_fee,
            electric_usage=elec_usage,
            electric_fee=electric_fee,
            hot_water_usage=hot_usage,
            hot_water_fee=hot_fee,
            other_fee=other_fee,
            due_date="2026-12-15",
            reading_date="2026-12-12",
            prev_water_reading=prev["water"]["reading"],
            prev_electric_reading=prev["electric"]["reading"],
            prev_hot_water_reading=prev["hot_water"]["reading"],
            current_water_reading=cur_water,
            current_electric_reading=cur_elec,
            current_hot_water_reading=cur_hot,
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
            rent_calc_note=period["calc_note"],
            save_meter_reading=True,
        )
        bill = db.get_bill(bill_id) or {}
        bill_keys = (
            "bill_month",
            "rent_amount",
            "water_usage",
            "water_fee",
            "electric_usage",
            "electric_fee",
            "hot_water_usage",
            "hot_water_fee",
            "other_fee",
            "total_amount",
            "due_date",
            "status",
            "reading_date",
            "prev_water_reading",
            "prev_electric_reading",
            "prev_hot_water_reading",
            "current_water_reading",
            "current_electric_reading",
            "current_hot_water_reading",
            "rent_start_date",
            "rent_end_date",
            "rent_calc_note",
        )
        payload = {
            "room": _row_public(
                room,
                (
                    "room_no",
                    "tenant_name",
                    "monthly_rent",
                    "water_price",
                    "electric_price",
                    "hot_water_price",
                    "fixed_fee",
                    "next_pay_date",
                    "status",
                ),
            ),
            "previous_readings": {
                "water": prev["water"]["reading"],
                "electric": prev["electric"]["reading"],
                "hot_water": prev["hot_water"]["reading"],
            },
            "usages": {
                "water": water_usage,
                "electric": elec_usage,
                "hot_water": hot_usage,
            },
            "period": {
                "rent_amount": money_str(period["rent_amount"]),
                "full_months": period["full_months"],
                "extra_days": period["extra_days"],
                "calc_note": period["calc_note"],
            },
            "reading_saved": reading_id is not None,
            "bill": _row_public(bill, bill_keys),
            "recomputed_total": money_str(
                db._bill_total(
                    bill["rent_amount"],
                    bill["water_fee"],
                    bill["electric_fee"],
                    bill["other_fee"],
                    hot_water_fee=bill.get("hot_water_fee") or 0,
                )
            ),
        }
        _write_or_compare("bill_generation_totals.json", payload)

    def test_reminders_and_notifier_snapshot(self) -> None:
        """逾期 + 即将到期未收 + 待交租 + 合同到期 + 通知正文。"""
        overdue_room = db.add_room(
            "G-201",
            tenant_name="逾期客",
            monthly_rent=800,
            next_pay_date="2026-11-01",
            end_date="2027-06-01",
            status=db.ROOM_STATUS_RENTED,
        )
        soon_room = db.add_room(
            "G-202",
            tenant_name="即将到期客",
            monthly_rent=1200,
            next_pay_date="2027-01-15",
            end_date="2026-12-20",
            status=db.ROOM_STATUS_RENTED,
        )
        upcoming_room = db.add_room(
            "G-203",
            tenant_name="待交租客",
            monthly_rent=900,
            next_pay_date="2026-12-14",
            end_date="2028-01-01",
            status=db.ROOM_STATUS_RENTED,
        )
        db.add_bill(
            overdue_room,
            "2026-11",
            rent_amount=800,
            water_fee=10,
            electric_fee=20,
            other_fee=0,
            due_date="2026-11-10",
            rent_start_date="2026-11-10",
            rent_end_date="2026-12-09",
        )
        db.add_bill(
            soon_room,
            "2026-12",
            rent_amount=1200,
            due_date="2026-12-15",
            rent_start_date="2026-12-15",
            rent_end_date="2027-01-14",
        )
        # 已收账单不应出现在未收提醒里
        db.add_bill(
            upcoming_room,
            "2026-11",
            rent_amount=900,
            due_date="2026-11-14",
            status=db.BILL_STATUS_PAID,
            paid_date="2026-11-14",
            rent_start_date="2026-11-14",
            rent_end_date="2026-12-13",
        )

        warnings = db.get_startup_warnings(today=FIXED_TODAY, pay_days=7, contract_days=30)
        subject, body, total = notifier.build_warning_message(warnings)

        def slim_bill(row: dict[str, Any]) -> dict[str, Any]:
            return {
                "room_no": row.get("room_no"),
                "tenant_name": row.get("tenant_name"),
                "bill_month": row.get("bill_month"),
                "due_date": row.get("due_date"),
                "total_amount": money_str(row.get("total_amount")),
                "days_overdue": row.get("days_overdue"),
                "days_left": row.get("days_left"),
            }

        def slim_room(row: dict[str, Any]) -> dict[str, Any]:
            return {
                "room_no": row.get("room_no"),
                "tenant_name": row.get("tenant_name"),
                "next_pay_date": row.get("next_pay_date"),
                "end_date": row.get("end_date"),
                "monthly_rent": money_str(row.get("monthly_rent")),
                "days_left": row.get("days_left"),
            }

        payload = {
            "today": warnings["today"],
            "overdue_bills": [slim_bill(r) for r in warnings["overdue_bills"]],
            "due_soon_bills": [slim_bill(r) for r in warnings["due_soon_bills"]],
            "upcoming_pay_rooms": [
                slim_room(r) for r in warnings["upcoming_pay_rooms"]
            ],
            "expiring_contracts": [
                slim_room(r) for r in warnings["expiring_contracts"]
            ],
            "notifier": {
                "subject": subject,
                "body": body,
                "total_count": total,
            },
        }
        _write_or_compare("reminders_and_notifier.json", payload)

    def test_v2_migration_money_fingerprint_snapshot(self) -> None:
        """V2→V4 迁移后金额指纹（红线：升级不得改钱）。"""
        path = db.DB_PATH
        conn = sqlite3.connect(path)
        try:
            conn.executescript(
                """
                DROP TABLE IF EXISTS bills;
                DROP TABLE IF EXISTS meter_readings;
                DROP TABLE IF EXISTS rooms;
                CREATE TABLE rooms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_no TEXT NOT NULL UNIQUE,
                    tenant_name TEXT NOT NULL DEFAULT '',
                    phone TEXT NOT NULL DEFAULT '',
                    monthly_rent REAL NOT NULL DEFAULT 0,
                    deposit REAL NOT NULL DEFAULT 0,
                    water_price REAL NOT NULL DEFAULT 0,
                    electric_price REAL NOT NULL DEFAULT 0,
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
                    water_reading REAL NOT NULL DEFAULT 0,
                    electric_reading REAL NOT NULL DEFAULT 0,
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
                    UNIQUE (room_id, bill_month)
                );
                PRAGMA user_version = 2;
                INSERT INTO rooms (
                    room_no, tenant_name, monthly_rent, water_price,
                    electric_price, fixed_fee, status, next_pay_date
                ) VALUES
                    ('MIG-A', '旧客A', 1500, 5, 1, 50, '在租', '2026-02-01'),
                    ('MIG-B', '旧客B', 2000.5, 3.55, 1.25, 0, '在租', '2026-03-01');
                INSERT INTO bills (
                    room_id, bill_month, rent_amount, water_fee,
                    electric_fee, other_fee, total_amount, due_date, status
                ) VALUES
                    (1, '2026-01', 1500, 25, 40, 50, 1615, '2026-01-05', '未收'),
                    (2, '2026-02', 2000.5, 12.35, 88.8, 0, 2101.65, '2026-02-05', '已收');
                UPDATE bills SET paid_date = '2026-02-05' WHERE bill_month = '2026-02';
                INSERT INTO meter_readings (
                    room_id, record_date, water_reading, electric_reading, notes
                ) VALUES (1, '2026-01-01', 10, 100, 'v2底数');
                """
            )
            conn.commit()
            version_before = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(version_before, 2)
        db.init_db()

        # Windows：显式 close，避免 TemporaryDirectory 清理时 WinError 32。
        check = sqlite3.connect(path)
        try:
            version_after = check.execute("PRAGMA user_version").fetchone()[0]
            room_cols = {
                row[1] for row in check.execute("PRAGMA table_info(rooms)")
            }
            bill_cols = {
                row[1] for row in check.execute("PRAGMA table_info(bills)")
            }
        finally:
            check.close()

        rooms = []
        for room_no in ("MIG-A", "MIG-B"):
            room = db.get_room_by_no(room_no) or {}
            rooms.append(
                {
                    "room_no": room.get("room_no"),
                    "tenant_name": room.get("tenant_name"),
                    "monthly_rent": money_str(room.get("monthly_rent")),
                    "water_price": money_str(room.get("water_price")),
                    "electric_price": money_str(room.get("electric_price")),
                    "hot_water_price": money_str(room.get("hot_water_price") or 0),
                    "fixed_fee": money_str(room.get("fixed_fee")),
                }
            )

        bills = []
        for room_no, month in (("MIG-A", "2026-01"), ("MIG-B", "2026-02")):
            room = db.get_room_by_no(room_no) or {}
            bill = db.get_bill_by_month(int(room["id"]), month) or {}
            bills.append(
                {
                    "room_no": room_no,
                    "bill_month": bill.get("bill_month"),
                    "rent_amount": money_str(bill.get("rent_amount")),
                    "water_fee": money_str(bill.get("water_fee")),
                    "electric_fee": money_str(bill.get("electric_fee")),
                    "other_fee": money_str(bill.get("other_fee")),
                    "total_amount": money_str(bill.get("total_amount")),
                    "status": bill.get("status"),
                    "rent_start_date": bill.get("rent_start_date") or "",
                    "rent_end_date": bill.get("rent_end_date") or "",
                    "hot_water_fee": money_str(bill.get("hot_water_fee") or 0),
                }
            )

        payload = {
            "version_before": version_before,
            "version_after": version_after,
            "has_hot_water_price_column": "hot_water_price" in room_cols,
            "has_rent_period_columns": "rent_start_date" in bill_cols
            and "rent_end_date" in bill_cols,
            "rooms": rooms,
            "bills": bills,
        }
        _write_or_compare("v2_migration_money_fingerprint.json", payload)


def main() -> int:
    # 去掉自定义 flag，避免 unittest 误解析。
    argv = [arg for arg in sys.argv[1:] if arg != "--update-golden"]
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(
        CharacterizationGoldenTests
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if UPDATE_GOLDEN:
        print(f"\n金标准夹具已更新：{GOLDEN_DIR}")
    if not result.wasSuccessful():
        return 1
    print(f"\n金标准特征化测试全部通过：{result.testsRun} 项")
    if argv:
        # 兼容 `python ... -v` 等；未知参数不致命。
        pass
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
