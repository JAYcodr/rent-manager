"""pywebview 前端桥接 API。

所有方法返回统一结构：
    {"ok": True, "data": ...}
或
    {"ok": False, "error": "中文错误提示"}

不依赖 tkinter，可直接被 pywebview js_api 调用，也可在单元测试中直接调用。
"""

from __future__ import annotations

import base64
import calendar
import datetime as dt
import functools
import os
import platform
import secrets
from rentmgr.db.connection import get_connection
from rentmgr.repos.common import _fetch_one
import subprocess
from pathlib import Path
from typing import Any, Callable

import database as db
import exporter
from rentmgr.db.connection_paths import preferred_db_path
from rentmgr.domain.constants import (
    BILL_STATUS_PAID,
    ROOM_STATUS_RENTED,
    ROOM_STATUS_VACANT,
)
from rentmgr.domain.money import money_float, quantize_money, sum_money
from rentmgr.domain.rent import add_months, calculate_period_rent, default_rent_period_for_pay_day
from rentmgr.repos.bills import delete_bill, get_bill, get_bill_by_month, list_bills
from rentmgr.repos.ledger import add_expense, delete_expense, list_expenses
from rentmgr.repos.meters import get_latest_utility_readings, list_meter_readings
from rentmgr.repos.reminders import get_expiring_contracts
from rentmgr.repos.rooms import (
    add_room,
    delete_room,
    get_room,
    list_rooms,
    pay_cycle_months,
    room_history_counts,
    update_room,
)
from rentmgr.services.billing import create_bill_with_optional_reading
from rentmgr.services.checkout import (
    batch_create_bills,
    checkout_room,
    move_in_tenant,
    preview_checkout,
)
from rentmgr.services.payments import (
    bill_outstanding,
    clear_pay_advance,
    mark_bill_unpaid,
    record_bill_payment,
    waive_bill_amount,
)
from rentmgr.services.receipts import (
    clear_signature_image,
    install_receipt_image,
    load_receipt_prefs,
    qr_image_path,
    save_payee_name,
    save_signature_png_bytes,
    signature_image_path,
    stamp_image_path,
)
from rentmgr.services.renewal import renew_room
from rentmgr.services.safety import (
    export_database_backup,
    restore_database_from_backup,
)
from rentmgr.services.stats import year_summary
from rentmgr.services.ui_prefs import load_ui_prefs, save_ui_prefs

_CYCLE_LABELS = {
    1: "月付",
    2: "两月付",
    3: "季付",
    6: "半年付",
    12: "年付",
}


def _api_action(fn: Callable[..., Any]) -> Callable[..., dict[str, Any]]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            data = fn(*args, **kwargs)
            return {"ok": True, "data": data}
        except Exception as exc:
            return {"ok": False, "error": str(exc) or "操作失败"}

    return wrapper


def _cycle_label(months: int) -> str:
    return _CYCLE_LABELS.get(int(months or 1), f"{int(months)}个月付")


def _today_iso() -> str:
    return dt.date.today().isoformat()


def _current_month() -> str:
    return dt.date.today().strftime("%Y-%m")


def _chinese_today(today: dt.date | None = None) -> str:
    d = today or dt.date.today()
    return f"{d.year}年{d.month}月{d.day}日"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + delta
    y, m0 = divmod(idx, 12)
    return y, m0 + 1


def _enrich_room(
    room: dict[str, Any],
    *,
    month: str,
    unpaid_by_room: dict[int, float],
    billed_room_ids: set[int],
    today_date: dt.date,
    readings_by_room: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rid = int(room["id"])
    if readings_by_room is not None:
        readings = readings_by_room.get(rid) or {"water": None, "electric": None, "hot_water": None}
    else:
        readings = get_latest_utility_readings(rid)
    cycle_m = pay_cycle_months(room)
    next_pay = str(room.get("next_pay_date") or "").strip()
    end_date = str(room.get("end_date") or "").strip()
    pay_day = 1
    days_to_bill: int | None = None
    if next_pay:
        try:
            np_date = dt.date.fromisoformat(next_pay)
            pay_day = np_date.day
            days_to_bill = (np_date - today_date).days
        except ValueError:
            pass
    expiring_days: int | None = None
    if end_date:
        try:
            ed_date = dt.date.fromisoformat(end_date)
            expiring_days = (ed_date - today_date).days
        except ValueError:
            pass
    water_item = readings.get("water") if isinstance(readings, dict) else None
    hot_item = readings.get("hot_water") if isinstance(readings, dict) else None
    elec_item = readings.get("electric") if isinstance(readings, dict) else None
    reading_dates = [
        str(item.get("record_date") or "")
        for item in (water_item, hot_item, elec_item)
        if isinstance(item, dict) and item.get("record_date")
    ]
    return {
        **room,
        "pay_cycle_months": cycle_m,
        "pay_cycle_label": _cycle_label(cycle_m),
        "pay_day": pay_day,
        "days_to_bill": days_to_bill,
        "expiring_days": expiring_days,
        "unpaid": round(unpaid_by_room.get(rid, 0.0), 2),
        "billed_this_month": rid in billed_room_ids,
        "cold_reading": water_item.get("reading") if isinstance(water_item, dict) else None,
        "hot_reading": hot_item.get("reading") if isinstance(hot_item, dict) else None,
        "elec_reading": elec_item.get("reading") if isinstance(elec_item, dict) else None,
        "reading_date": max(reading_dates) if reading_dates else "",
    }


def _default_period(room, bill_month):
    room_id = int(room["id"])
    from rentmgr.domain.rent import next_rent_period_for_room
    from rentmgr.services.checkout import _latest_rent_end

    next_pay = str(room.get("next_pay_date") or room.get("start_date") or "").strip()
    pay_day = int(next_pay[8:10]) if len(next_pay) >= 10 and next_pay[8:10].isdigit() else 1
    start_str = str(room.get("start_date") or "").strip()
    if len(start_str) >= 10 and start_str[8:10].isdigit():
        start_day = int(start_str[8:10])
        if start_day > pay_day and pay_day in (28, 29, 30):
            pay_day = start_day
    prev_end = _latest_rent_end(room_id, room, before_month=bill_month)
    rent_start, rent_end = next_rent_period_for_room(
        bill_month, pay_day, pay_cycle_months(room), prev_rent_end=prev_end
    )
    return rent_start, rent_end


def _quote_period(room, start, end, submitted=None):
    if not room or not start or not end:
        raise ValueError("请填写完整租期")
    if dt.date.fromisoformat(end) == dt.date.max:
        raise ValueError("截止日超出可顺延范围")
    quote = calculate_period_rent(room["monthly_rent"], start, end)
    if submitted is not None and quote["rent_amount"] != submitted.get("rent_amount"):
        raise ValueError("租金已变化，请刷新后重新确认")
    return quote


def _enrich_bill(
    bill: dict[str, Any],
    rooms_by_id: dict[int, dict[str, Any]],
    today_date: dt.date,
) -> dict[str, Any]:
    rid = int(bill["room_id"])
    room = rooms_by_id.get(rid, {})
    rem = bill_outstanding(bill)
    due = str(bill.get("due_date") or "").strip()
    overdue_days = 0
    due_in_days: int | None = None
    if due and rem > 0:
        try:
            due_d = dt.date.fromisoformat(due)
            diff = (due_d - today_date).days
            if diff < 0:
                overdue_days = -diff
            else:
                due_in_days = diff
        except ValueError:
            pass
    tenant = str(bill.get("tenant_name") or "").strip() or str(
        room.get("tenant_name") or ""
    )
    return {
        **bill,
        "room_no": str(room.get("room_no") or ""),
        "tenant_display": tenant,
        "outstanding": rem,
        "overdue_days": overdue_days,
        "due_in_days": due_in_days,
    }


def _image_file_to_data_uri(path_str: str) -> str:
    if not path_str or not os.path.isfile(path_str):
        return ""
    ext = Path(path_str).suffix.lower().lstrip(".") or "png"
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
    with open(path_str, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    return f"data:{mime};base64,{b64}"


class RentManagerApi:
    """暴露给 pywebview 前端的 Python API 对象。"""

    def __init__(self) -> None:
        self._window: Any = None
        self._last_collection = None

    def attach_window(self, window: Any) -> None:
        self._window = window

    @_api_action
    def phone_status(self):
        import notifier
        config, state = notifier.load_config(), notifier.load_state()
        state.pop("reminded", None)
        return dict(enabled=config["enabled"], send_time=config["send_time"], **state)

    @_api_action
    def phone_settings(self):
        import notifier
        config = notifier.load_config()
        config["has_code"] = bool(config.pop("auth_code"))
        state = notifier.load_state()
        state.pop("reminded", None)
        return dict(config=config, state=state,
                    preview=notifier.build_warning_html(notifier.sample_data(), sample=True))

    @_api_action
    def phone_action(self, action, payload):
        import notifier
        if action == "send":
            ok, message = notifier.run_scheduled_check(force=True)
            if not ok:
                raise ValueError(message)
            return message
        if action not in ("save", "test"):
            raise ValueError("未知通知操作")
        saved = notifier.load_config()
        # 不向网页回传已存授权码，也不允许页面改写 SMTP 服务器。
        keys = ("enabled", "sender_email", "receiver_email", "send_time",
                "pay_days", "contract_days", "skip_if_empty")
        config = {**saved, **{key: payload[key] for key in keys if key in payload}}
        if payload.get("auth_code") or config["sender_email"] != saved["sender_email"]:
            config["auth_code"] = payload.get("auth_code", "")
        if not config["send_time"]:
            raise ValueError("请选择每天的提醒时间")
        for key in ("pay_days", "contract_days"):
            if type(config[key]) is not int or not 0 <= config[key] <= 3650:
                raise ValueError("提前天数请填写 0 到 3650 的整数")
        config = notifier.validate_config(config, action == "test" or config["enabled"])
        if action == "test":
            return notifier.send_test_notification(config)
        notifier.save_config(config)
        return "已保存，每天 " + config["send_time"] + " 检查，有需要才提醒" if config["enabled"] else "已保存，自动提醒已关闭"

    # ── 1. 首页与全局状态 ──────────────────────────────────────
    @_api_action
    def get_dashboard(self, month: str | None = None) -> dict[str, Any]:
        target_month = (month or _current_month()).strip()
        today_date = dt.date.today()

        rooms = list_rooms()
        bills = list_bills()
        rooms_by_id = {int(r["id"]): r for r in rooms}

        unpaid_by_room: dict[int, float] = {}
        billed_room_ids: set[int] = set()
        for b in bills:
            rid = int(b["room_id"])
            rem = bill_outstanding(b)
            if rem > 0:
                unpaid_by_room[rid] = unpaid_by_room.get(rid, 0.0) + rem
            if str(b.get("bill_month") or "") == target_month:
                billed_room_ids.add(rid)

        from rentmgr.repos.meters import get_all_latest_utility_readings

        readings_by_room = get_all_latest_utility_readings()
        enriched_rooms = [
            _enrich_room(
                r,
                month=target_month,
                unpaid_by_room=unpaid_by_room,
                billed_room_ids=billed_room_ids,
                today_date=today_date,
                readings_by_room=readings_by_room,
            )
            for r in rooms
        ]
        enriched_bills = [_enrich_bill(b, rooms_by_id, today_date) for b in bills]

        unpaid_bills = [b for b in enriched_bills if b["outstanding"] > 0]
        unpaid_bills.sort(
            key=lambda b: (-b["overdue_days"], b.get("due_date") or "9999-99-99", b["room_no"])
        )

        need_bill_rooms = [
            r
            for r in enriched_rooms
            if r.get("status") == ROOM_STATUS_RENTED and not r["billed_this_month"]
        ]
        expiring_raw = get_expiring_contracts(days=30, today=today_date)
        expiring_ids = {int(x["id"]) for x in expiring_raw}
        expiring_rooms = [r for r in enriched_rooms if int(r["id"]) in expiring_ids]

        from rentmgr.services.payments import collected_amount_for_period

        paid_now = collected_amount_for_period(target_month)
        unpaid_amt = money_float(
            sum_money([b["outstanding"] for b in unpaid_bills], field="unpaid_amt")
        )
        total_expected = money_float(sum_money([paid_now, unpaid_amt], field="expected"))
        rate = round((paid_now / total_expected) * 100) if total_expected > 0 else 100

        occ_count = sum(1 for r in enriched_rooms if r.get("status") == ROOM_STATUS_RENTED)
        vac_count = len(enriched_rooms) - occ_count

        return {
            "today": today_date.isoformat(),
            "today_chinese": _chinese_today(today_date),
            "current_month": target_month,
            "kpis": {
                "paid_this_month": paid_now,
                "unpaid_amount": unpaid_amt,
                "unpaid_count": len(unpaid_bills),
                "collection_rate": rate,
                "occupied_count": occ_count,
                "vacant_count": vac_count,
                "total_rooms": len(enriched_rooms),
            },
            "unpaid_bills": unpaid_bills,
            "need_bill_rooms": need_bill_rooms,
            "expiring_rooms": expiring_rooms,
            "todo_total": len(unpaid_bills) + len(need_bill_rooms) + len(expiring_rooms),
        }

    # ── 2. 房间管理 ────────────────────────────────────────────
    @_api_action
    def list_rooms(self, month: str | None = None) -> list[dict[str, Any]]:
        target_month = (month or _current_month()).strip()
        today_date = dt.date.today()
        rooms = list_rooms()
        bills = list_bills()
        unpaid_by_room: dict[int, float] = {}
        billed_room_ids: set[int] = set()
        for b in bills:
            rid = int(b["room_id"])
            rem = bill_outstanding(b)
            if rem > 0:
                unpaid_by_room[rid] = unpaid_by_room.get(rid, 0.0) + rem
            if str(b.get("bill_month") or "") == target_month:
                billed_room_ids.add(rid)
        from rentmgr.repos.meters import get_all_latest_utility_readings

        readings_by_room = get_all_latest_utility_readings()
        return [
            _enrich_room(
                r,
                month=target_month,
                unpaid_by_room=unpaid_by_room,
                billed_room_ids=billed_room_ids,
                today_date=today_date,
                readings_by_room=readings_by_room,
            )
            for r in rooms
        ]

    @_api_action
    def get_room_detail(self, room_id: int) -> dict[str, Any]:
        rid = int(room_id)
        room = get_room(rid)
        if room is None:
            raise ValueError("房间不存在")
        today_date = dt.date.today()
        target_month = _current_month()
        bills = list_bills(room_id=rid)
        unpaid_total = sum(bill_outstanding(b) for b in bills)
        billed_this_month = any(str(b.get("bill_month") or "") == target_month for b in bills)
        enriched = _enrich_room(
            room,
            month=target_month,
            unpaid_by_room={rid: unpaid_total},
            billed_room_ids={rid} if billed_this_month else set(),
            today_date=today_date,
        )
        rooms_by_id = {rid: room}
        enriched_bills = [_enrich_bill(b, rooms_by_id, today_date) for b in bills]
        meters = list_meter_readings(rid, limit=20)
        counts = room_history_counts(rid)
        return {
            "room": enriched,
            "bills": enriched_bills,
            "meters": meters,
            "history_counts": counts,
        }

    @_api_action
    def create_room(self, payload: dict[str, Any]) -> dict[str, Any]:
        def _num_or_default(key: str, default: float) -> float:
            val = payload.get(key)
            if val is None or str(val).strip() == "":
                return default
            return float(val)

        def _opt_num(key: str) -> float | None:
            val = payload.get(key)
            if val is None or str(val).strip() == "":
                return None
            return float(val)

        status = str(payload.get("status") or ROOM_STATUS_RENTED).strip()
        if status not in (ROOM_STATUS_RENTED, ROOM_STATUS_VACANT):
            status = ROOM_STATUS_RENTED
        start_date = str(payload.get("start_date") or "").strip()
        rid = add_room(
            room_no=str(payload.get("room_no") or "").strip(),
            tenant_name=str(payload.get("tenant_name") or "").strip(),
            phone=str(payload.get("phone") or "").strip(),
            monthly_rent=_num_or_default("monthly_rent", 0.0),
            deposit=_num_or_default("deposit", 0.0),
            water_price=_num_or_default("water_price", 4.5),
            electric_price=_num_or_default("electric_price", 0.85),
            hot_water_price=_num_or_default("hot_water_price", 22.0),
            fixed_fee=_num_or_default("fixed_fee", 0.0),
            start_date=start_date,
            end_date=str(payload.get("end_date") or "").strip(),
            next_pay_date=str(payload.get("next_pay_date") or "").strip(),
            status=status,
            notes=str(payload.get("notes") or "").strip(),
            fixed_fee_note=str(payload.get("fixed_fee_note") or "").strip(),
            pay_cycle=int(_num_or_default("pay_cycle", 1)),
        )
        init_water = _opt_num("init_water")
        init_hot = _opt_num("init_hot_water")
        init_elec = _opt_num("init_electric")
        if status == ROOM_STATUS_RENTED and any(
            v is not None for v in (init_water, init_hot, init_elec)
        ):
            from rentmgr.repos.meters import add_meter_reading

            add_meter_reading(
                rid,
                start_date or _today_iso(),
                init_water,
                init_elec,
                "初始入住底数",
                hot_water_reading=init_hot,
            )
        return get_room(rid) or {"id": rid}

    @_api_action
    def update_room_info(self, room_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        rid = int(room_id)
        existing = get_room(rid)
        if existing is None:
            raise ValueError("房间不存在")
        if (
            str(existing.get("status") or "") == ROOM_STATUS_RENTED
            and str(payload.get("status") or "").strip() == ROOM_STATUS_VACANT
        ):
            raise ValueError("在租房间不能直接改为空置，请使用「办理退租」以完成押金与账单结算")
        allowed = (
            "room_no",
            "tenant_name",
            "phone",
            "monthly_rent",
            "deposit",
            "water_price",
            "electric_price",
            "hot_water_price",
            "fixed_fee",
            "start_date",
            "end_date",
            "next_pay_date",
            "status",
            "notes",
            "fixed_fee_note",
            "pay_cycle",
        )
        fields = {k: payload[k] for k in allowed if k in payload}
        update_room(rid, **fields)
        return get_room(rid) or {"id": rid}

    @_api_action
    def delete_room(self, room_id: int) -> bool:
        return delete_room(int(room_id))

    @_api_action
    def move_in_tenant(self, room_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return move_in_tenant(
            int(room_id),
            tenant_name=str(payload.get("tenant_name") or "").strip(),
            phone=str(payload.get("phone") or "").strip(),
            monthly_rent=payload.get("monthly_rent", 0),
            deposit=payload.get("deposit", 0),
            start_date=str(payload.get("start_date") or _today_iso()).strip(),
            end_date=str(payload.get("end_date") or "").strip(),
            next_pay_date=str(payload.get("next_pay_date") or "").strip(),
            water=payload.get("water"),
            electric=payload.get("electric"),
            hot_water=payload.get("hot_water"),
        )

    @_api_action
    def renew_room(self, room_id: int, months: int = 12) -> dict[str, Any]:
        return renew_room(int(room_id), int(months))

    @_api_action
    def preview_checkout(self, room_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return preview_checkout(
            int(room_id),
            checkout_date=str(payload.get("checkout_date") or _today_iso()),
            water=payload.get("water"),
            electric=payload.get("electric"),
            hot_water=payload.get("hot_water"),
            deduction_amount=payload.get("deduction_amount", 0),
            deduction_note=str(payload.get("deduction_note") or ""),
        )

    @_api_action
    def checkout_room(self, room_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return checkout_room(
            int(room_id),
            checkout_date=str(payload.get("checkout_date") or _today_iso()),
            water=payload.get("water"),
            electric=payload.get("electric"),
            hot_water=payload.get("hot_water"),
            deduction_amount=payload.get("deduction_amount", 0),
            deduction_note=str(payload.get("deduction_note") or ""),
        )

    # ── 3. 抄表出账与收据 ──────────────────────────────────────
    @_api_action
    def get_billing_context(self, bill_month: str | None = None) -> dict[str, Any]:
        month = (bill_month or _current_month()).strip()
        today_date = dt.date.today()
        rooms = list_rooms()
        bills = list_bills()
        rooms_by_id = {int(r["id"]): r for r in rooms}

        unpaid_by_room: dict[int, float] = {}
        billed_room_ids: set[int] = set()
        for b in bills:
            rid = int(b["room_id"])
            rem = bill_outstanding(b)
            if rem > 0:
                unpaid_by_room[rid] = unpaid_by_room.get(rid, 0.0) + rem
            if str(b.get("bill_month") or "") == month:
                billed_room_ids.add(rid)

        from rentmgr.repos.meters import get_all_latest_utility_readings

        readings_by_room = get_all_latest_utility_readings()
        occupied_rooms = [
            _enrich_room(
                r,
                month=month,
                unpaid_by_room=unpaid_by_room,
                billed_room_ids=billed_room_ids,
                today_date=today_date,
                readings_by_room=readings_by_room,
            )
            for r in rooms
            if r.get("status") == ROOM_STATUS_RENTED
        ]
        recent_bills = [_enrich_bill(b, rooms_by_id, today_date) for b in bills[:80]]
        return {
            "bill_month": month,
            "occupied_rooms": occupied_rooms,
            "recent_bills": recent_bills,
        }

    @_api_action
    def preview_rent_period(self, room_id, bill_month, start="", end=""):
        room = get_room(int(room_id))
        if not room:
            raise ValueError("房间不存在")
        if not start and not end:
            start, end = _default_period(room, bill_month)
        return dict(start=start, end=end, **_quote_period(room, start, end))

    @_api_action
    def create_bill(self, payload: dict[str, Any]) -> dict[str, Any]:
        room_id = int(payload["room_id"])
        room = get_room(room_id)
        if room is None:
            raise ValueError("房间不存在")

        bill_month = str(payload.get("bill_month") or _current_month()).strip()
        due_date = str(payload.get("due_date") or "").replace("/", "-").strip()
        reading_date = str(payload.get("reading_date") or _today_iso()).strip()
        rent_start = str(payload.get("rent_start_date") or "").strip()
        rent_end = str(payload.get("rent_end_date") or "").strip()
        rent_note = str(payload.get("rent_calc_note") or "").strip()
        if bool(rent_start) != bool(rent_end):
            raise ValueError("请同时填写房租起止日")
        if payload.get("custom_period"):
            rent_note = _quote_period(room, rent_start, rent_end, payload)["calc_note"]
        elif not rent_start:
            rent_start, rent_end = _default_period(room, bill_month)
            rent_note = rent_note or f"{rent_start} 至 {rent_end}"

        def _opt_float(key: str) -> float | None:
            val = payload.get(key)
            if val is None or val == "":
                return None
            return float(val)

        meter_replacement = payload.get("meter_replacement")
        reading_id, bill_id = create_bill_with_optional_reading(
            room_id=room_id,
            bill_month=bill_month,
            rent_amount=float(payload.get("rent_amount") or 0),
            water_usage=float(payload.get("water_usage") or 0),
            water_fee=float(payload.get("water_fee") or 0),
            electric_usage=float(payload.get("electric_usage") or 0),
            electric_fee=float(payload.get("electric_fee") or 0),
            hot_water_usage=float(payload.get("hot_water_usage") or 0),
            hot_water_fee=float(payload.get("hot_water_fee") or 0),
            other_fee=float(payload.get("other_fee") or 0),
            total_amount=None if payload.get("custom_period") else _opt_float("total_amount"),
            due_date=due_date,
            reading_date=reading_date,
            prev_water_reading=_opt_float("prev_water_reading"),
            prev_electric_reading=_opt_float("prev_electric_reading"),
            current_water_reading=_opt_float("current_water_reading"),
            current_electric_reading=_opt_float("current_electric_reading"),
            prev_hot_water_reading=_opt_float("prev_hot_water_reading"),
            current_hot_water_reading=_opt_float("current_hot_water_reading"),
            rent_start_date=rent_start,
            rent_end_date=rent_end,
            rent_calc_note=rent_note,
            save_meter_reading=bool(payload.get("save_meter_reading", True)),
            meter_notes=str(payload.get("meter_notes") or "抄表出账"),
            meter_replacement=meter_replacement if isinstance(meter_replacement, dict) else None,
            extra_fee_note=str(payload.get("extra_fee_note") or ""),
        )
        bill = get_bill(bill_id) if bill_id else None
        return {"bill_id": bill_id, "reading_id": reading_id, "bill": bill}

    @_api_action
    def batch_create_bills(self, bill_month: str | None = None) -> dict[str, Any]:
        month = (bill_month or _current_month()).strip()
        rooms = list_rooms(status=ROOM_STATUS_RENTED)
        rows: list[dict[str, Any]] = []
        for r in rooms:
            rid = int(r["id"])
            if get_bill_by_month(rid, month) is not None:
                continue
            cycle_m = pay_cycle_months(r)
            rent = float(r.get("monthly_rent") or 0) * cycle_m
            fixed = float(r.get("fixed_fee") or 0) * cycle_m
            due = str(r.get("next_pay_date") or "").strip()
            if not due:
                due = f"{month}-01"
            rows.append(
                {
                    "room_id": rid,
                    "rent_amount": rent,
                    "other_fee": fixed,
                    "total_amount": round(rent + fixed, 2),
                    "due_date": due,
                }
            )
        if not rows:
            return {"created_count": 0, "skipped_count": len(rooms), "created_bill_ids": []}
        res = batch_create_bills(month, rows)
        done = res.get("done") or []
        skipped = res.get("skipped") or []
        return {
            "created_count": len(done),
            "skipped_count": len(skipped) + (len(rooms) - len(rows)),
            "created_bill_ids": [x["bill_id"] for x in done if x.get("bill_id") is not None],
            "done": done,
            "skipped": skipped,
        }

    @_api_action
    def get_wechat_text(self, bill_id: int) -> str:
        bill = get_bill(int(bill_id))
        if bill is None:
            raise ValueError("账单不存在")
        room = get_room(int(bill["room_id"])) or {}
        room_no = room.get("room_no") or ""
        tenant = bill.get("tenant_name") or room.get("tenant_name") or "租客"
        rem = bill_outstanding(bill)
        total = float(bill.get("total_amount") or 0)
        due = bill.get("due_date") or "近期"
        parts = [
            f"{tenant}您好，{room_no}室 {bill.get('bill_month', '')} 房租水电账单已生成：",
            f"• 房租：¥{float(bill.get('rent_amount') or 0):.2f}",
        ]
        if bill.get("rent_start_date") and bill.get("rent_end_date"):
            parts.append(f"• 租期：{bill['rent_start_date']} 至 {bill['rent_end_date']}")
        if float(bill.get("water_fee") or 0) > 0:
            parts.append(
                f"• 冷水费（{bill.get('water_usage', 0)}吨）：¥{float(bill['water_fee']):.2f}"
            )
        if float(bill.get("hot_water_fee") or 0) > 0:
            parts.append(
                f"• 热水费（{bill.get('hot_water_usage', 0)}吨）：¥{float(bill['hot_water_fee']):.2f}"
            )
        if float(bill.get("electric_fee") or 0) > 0:
            parts.append(
                f"• 电费（{bill.get('electric_usage', 0)}度）：¥{float(bill['electric_fee']):.2f}"
            )
        if float(bill.get("other_fee") or 0) != 0:
            parts.append(f"• 固定杂费/临时项：¥{float(bill['other_fee']):.2f}")
        parts.append(f"合计：¥{total:.2f}，当前尚欠：¥{rem:.2f}。")
        parts.append(f"请于 {due} 前转账，谢谢！")
        return "\n".join(parts)

    @_api_action
    def copy_to_clipboard(self, text: str) -> bool:
        content = str(text or "")
        sys_name = platform.system()
        if sys_name == "Darwin":
            subprocess.run(["pbcopy"], input=content.encode("utf-8"), check=True)
            return True
        if sys_name == "Windows":
            subprocess.run(["clip"], input=content.encode("utf-16le"), check=True)
            return True
        return False

    @_api_action
    def delete_bill(self, bill_id: int) -> bool:
        return delete_bill(int(bill_id))

    @_api_action
    def update_bill_info(self, bill_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        from rentmgr.repos.bills import update_bill

        bid = int(bill_id)
        allowed = (
            "rent_amount",
            "water_usage",
            "water_fee",
            "hot_water_usage",
            "hot_water_fee",
            "electric_usage",
            "electric_fee",
            "other_fee",
            "due_date",
            "reading_date",
            "prev_water_reading",
            "current_water_reading",
            "prev_hot_water_reading",
            "current_hot_water_reading",
            "prev_electric_reading",
            "current_electric_reading",
            "extra_fee_note",
        )
        fields = {k: payload[k] for k in allowed if k in payload}
        bill = get_bill(bid)
        if not bill:
            raise ValueError("账单不存在")
        if "due_date" in fields:
            if bill_outstanding(bill) <= 0:
                raise ValueError("已结清的账单不能延期")
            fields["due_date"] = dt.date.fromisoformat(fields["due_date"]).isoformat()
        if "rent_start_date" in payload or "rent_end_date" in payload:
            if bill.get("paid_amount") or bill.get("waive_amount") or bill_outstanding(bill) <= 0:
                raise ValueError("有收款或抹零记录，不能修改租期")
            if bill.get("rent_calc_note") == "退租水电结算":
                raise ValueError("退租水电单不能修改租期")
            start, end = payload.get("rent_start_date"), payload.get("rent_end_date")
            quote = _quote_period(get_room(bill["room_id"]), start, end, payload)
            fields.update(rent_start_date=start, rent_end_date=end,
                          rent_calc_note=quote["calc_note"], rent_amount=quote["rent_amount"])
        update_bill(bid, **fields)
        return get_bill(bid) or {"id": bid}

    @_api_action
    def export_bills_excel(self, bill_month: str | None = None) -> dict[str, Any]:
        records = list_bills(bill_month=bill_month or None)
        path = exporter.export_bills_csv(records=records)
        return {"path": path, "filename": os.path.basename(path)}

    @_api_action
    def export_bill_print(self, bill_id: int) -> dict[str, Any]:
        prefs = load_receipt_prefs()
        payee = str(prefs.get("payee_name") or "").strip()
        path = exporter.export_bill_print_html(
            int(bill_id),
            payee_name=payee,
            include_qr=False,
        )
        return {"path": path, "filename": os.path.basename(path)}

    @_api_action
    def open_path(self, path: str, reveal: bool = False) -> bool:
        target = os.path.abspath(str(path or "").strip())
        if not target or not os.path.exists(target):
            raise ValueError("找不到要打开的文件或目录")
        sys_name = platform.system()
        if sys_name == "Darwin":
            cmd = ["open", "-R", target] if reveal else ["open", target]
            subprocess.Popen(cmd)
            return True
        if sys_name == "Windows":
            if reveal:
                subprocess.Popen(["explorer", "/select,", target])
            else:
                os.startfile(target)  # type: ignore[attr-defined]
            return True
        subprocess.Popen(["xdg-open", os.path.dirname(target) if reveal else target])
        return True

    # ── 4. 收款与撤回 ──────────────────────────────────────────
    @_api_action
    def record_payment(
        self,
        bill_id: int,
        amount: float = 0.0,
        waive_amount: float = 0.0,
        advance_next_pay: bool = True,
        payment_method: str = "微信",
    ) -> dict[str, Any]:
        bid = int(bill_id)
        # 实收、抹零和顺延同一事务提交，撤回只恢复本次操作前的状态。
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            bill = _fetch_one(conn, "SELECT * FROM bills WHERE id=?", (bid,))
            if bill is None:
                raise ValueError("账单不存在")
            room = _fetch_one(conn, "SELECT * FROM rooms WHERE id=?", (bill["room_id"],))
            amt = round(float(amount or 0), 2)
            waive = round(float(waive_amount or 0), 2)
            if amt < 0 or waive < 0:
                raise ValueError("实收金额和抹零金额不能为负数")
            if amt <= 0 and waive <= 0:
                raise ValueError("实收金额和抹零金额不能同时为 0")

            left = quantize_money(bill_outstanding(bill), "尚欠")
            if quantize_money(amt, "收款金额") + quantize_money(waive, "抹零金额") > left:
                raise ValueError(f"实收与抹零合计不能超过当前尚欠 {left}")

            updated = bill
            if amt > 0:
                updated = record_bill_payment(bid, amt, payment_method=payment_method, conn=conn)
            if waive > 0:
                updated = waive_bill_amount(bid, waive, conn=conn)

            settled = str(updated.get("status") or "") == BILL_STATUS_PAID
            advanced_to = ""
            if settled and advance_next_pay and room is not None:
                old_next = str(room.get("next_pay_date") or "").strip()
                bill_due = str(bill.get("due_date") or "").strip()
                # P1-6：只有当前这一期（或更晚）的账单收齐时才顺延下次交租日，补收旧账绝不顺延。
                should_advance = (not old_next) or (not bill_due) or (bill_due >= old_next)
                # 延期只改变催款日。已有租期时按实际覆盖区间推进，补旧账不得跳期。
                end = bill.get("rent_end_date")
                if not end and old_next and str(bill.get("bill_month") or "") < old_next[:7]:
                    should_advance = False
                if end:
                    new_next = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
                    should_advance = not old_next or new_next > old_next
                if should_advance and not end:
                    try:
                        base_date = dt.date.fromisoformat(old_next) if old_next else dt.date.today()
                    except ValueError:
                        base_date = dt.date.today()
                        old_next = ""
                    anchor_day: int | None = None
                    start_str = str(room.get("start_date") or "").strip()
                    if len(start_str) >= 10 and start_str[8:10].isdigit():
                        s_day = int(start_str[8:10])
                        if s_day > base_date.day and base_date.day in (28, 29, 30):
                            anchor_day = s_day
                    span = pay_cycle_months(room)
                    new_next = add_months(base_date, span, anchor_day=anchor_day).isoformat()
                if should_advance:
                    conn.execute("UPDATE rooms SET next_pay_date=? WHERE id=?", (new_next, room["id"]))
                    conn.execute("UPDATE bills SET pay_advanced=1, pay_advance_from=?, pay_advance_to=? WHERE id=?",
                                 (old_next, new_next, bid))
                    advanced_to = new_next

            after = _fetch_one(conn, "SELECT * FROM bills WHERE id=?", (bid,))
            payment_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0] if amt else None
            token = secrets.token_hex(16)
        self._last_collection = (token, bill, after, payment_id, advanced_to)
        return {
            "bill": after,
            "undo_token": token,
            "settled": settled,
            "advanced_next_pay_date": advanced_to,
        }

    @_api_action
    def undo_last_collection(self, token: str) -> bool:
        with get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            snapshot = self._last_collection
            if not snapshot or snapshot[0] != token:
                raise ValueError("只能撤回最近一次收款")
            _, before, after, payment_id, advanced_to = snapshot
            bid = before["id"]
            current = _fetch_one(conn, "SELECT * FROM bills WHERE id=?", (bid,))
            if current != after:
                raise ValueError("账单已经变动，请重新核对")
            if advanced_to:
                changed = conn.execute(
                    "UPDATE rooms SET next_pay_date=? WHERE id=? AND next_pay_date=?",
                    (after["pay_advance_from"], before["room_id"], advanced_to))
                if not changed.rowcount:
                    raise ValueError("交租日已变动，请重新核对")
            if payment_id:
                removed = conn.execute("DELETE FROM bill_payments WHERE id=? AND bill_id=?", (payment_id, bid))
                if not removed.rowcount:
                    raise ValueError("收款记录已变动，请重新核对")
            conn.execute("""UPDATE bills SET status=:status, paid_date=:paid_date,
                paid_amount=:paid_amount, waive_amount=:waive_amount, payment_method=:payment_method,
                pay_advanced=:pay_advanced, pay_advance_from=:pay_advance_from,
                pay_advance_to=:pay_advance_to WHERE id=:id""", before)
        self._last_collection = None
        return True

    @_api_action
    def undo_bill_payment(self, bill_id: int) -> dict[str, Any]:
        bid = int(bill_id)
        bill = get_bill(bid)
        if bill is None:
            raise ValueError("账单不存在")
        ok = mark_bill_unpaid(bid)
        if ok and bill.get("pay_advanced"):
            room = get_room(int(bill["room_id"]))
            adv_to = str(bill.get("pay_advance_to") or "").strip()
            adv_from = str(bill.get("pay_advance_from") or "").strip()
            if room is not None and str(room.get("next_pay_date") or "").strip() == adv_to:
                update_room(int(room["id"]), next_pay_date=adv_from)
            clear_pay_advance(bid)
        return {"undone": ok, "bill": get_bill(bid)}

    # ── 5. 收支账本 ────────────────────────────────────────────
    @_api_action
    def get_ledger(self, year: int | None = None, month: str | None = None) -> dict[str, Any]:
        from rentmgr.services.payments import collected_amount_for_period

        today_date = dt.date.today()
        target_year = int(year or today_date.year)
        if month:
            target_month = month.strip()
        elif target_year == today_date.year:
            target_month = today_date.strftime("%Y-%m")
        else:
            target_month = f"{target_year:04d}-12"

        summary = year_summary(target_year)
        expenses = list_expenses(year=target_year)

        paid_month = collected_amount_for_period(target_month)
        month_exp_parts = [
            float(e.get("amount") or 0)
            for e in expenses
            if str(e.get("expense_date") or "").startswith(target_month)
        ]
        exp_month = money_float(sum_money(month_exp_parts, field="exp_month"))
        net_month = money_float(sum_money([paid_month, -exp_month], field="net_month"))

        cur_y, cur_m = map(int, target_month.split("-"))
        history: list[dict[str, Any]] = []
        for delta in range(-5, 1):
            y, m = _shift_month(cur_y, cur_m, delta)
            ym = f"{y:04d}-{m:02d}"
            val = collected_amount_for_period(ym)
            history.append({"month": ym, "label": f"{m}月", "value": val})

        return {
            "year": target_year,
            "current_month": target_month,
            "month_kpis": {
                "paid": paid_month,
                "expenses": exp_month,
                "net": net_month,
                "expense_count": len(month_exp_parts),
            },
            "year_summary": summary,
            "expenses": expenses,
            "monthly_history": history,
        }

    @_api_action
    def add_expense(self, payload: dict[str, Any]) -> dict[str, Any]:
        exp_id = add_expense(
            expense_date=str(payload.get("expense_date") or _today_iso()).strip(),
            amount=float(payload.get("amount") or 0),
            category=str(payload.get("category") or "维修").strip(),
            room_id=int(payload["room_id"]) if payload.get("room_id") else None,
            note=str(payload.get("note") or "").strip(),
        )
        return {"id": exp_id}

    @_api_action
    def delete_expense(self, expense_id: int) -> bool:
        return delete_expense(int(expense_id))

    # ── 6. 备份、设置与素材 ────────────────────────────────────
    @_api_action
    def get_backup_info(self) -> dict[str, Any]:
        from rentmgr.db.backup import find_recent_backups
        from rentmgr.db.connection_paths import _resolve_db_path

        db_path = _resolve_db_path()
        data_dir = os.path.dirname(os.path.abspath(db_path))
        backup_dir = os.path.join(data_dir, "backups")
        backups: list[dict[str, Any]] = []
        for full in find_recent_backups(db_path, limit=15):
            try:
                size_kb = round(os.path.getsize(full) / 1024, 1)
                mtime = dt.datetime.fromtimestamp(os.path.getmtime(full)).strftime(
                    "%Y-%m-%d %H:%M"
                )
            except OSError:
                continue
            backups.append(
                {
                    "name": os.path.basename(full),
                    "path": full,
                    "size_kb": size_kb,
                    "mtime": mtime,
                }
            )
        return {
            "db_path": db_path,
            "data_dir": data_dir,
            "backup_dir": backup_dir,
            "recent_backups": backups,
        }

    @_api_action
    def export_backup(self, dest_path: str | None = None) -> dict[str, Any]:
        from rentmgr.db.connection_paths import _resolve_db_path

        target = dest_path
        if self._window is not None and not target:
            import webview

            file_dialog = getattr(webview, "FileDialog", None)
            save_mode = file_dialog.SAVE if file_dialog is not None else webview.SAVE_DIALOG
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            res = self._window.create_file_dialog(
                save_mode,
                save_filename=f"rent_backup_{stamp}.db",
                file_types=("SQLite 数据库 (*.db)", "备份文件 (*.bak)"),
            )
            if not res:
                return {"cancelled": True, "path": ""}
            target = res if isinstance(res, str) else res[0]
        if not target:
            db_path = _resolve_db_path()
            backup_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")
            os.makedirs(backup_dir, exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            target = os.path.join(backup_dir, f"manual_backup_{stamp}.db")
        saved = export_database_backup(target)
        return {"cancelled": False, "path": saved}

    @_api_action
    def restore_backup(self, backup_path: str | None = None) -> dict[str, Any]:
        from rentmgr.db.connection_paths import _resolve_db_path

        target = backup_path
        from_dialog = False
        if not target and self._window is not None:
            import webview

            file_dialog = getattr(webview, "FileDialog", None)
            open_mode = file_dialog.OPEN if file_dialog is not None else webview.OPEN_DIALOG
            res = self._window.create_file_dialog(
                open_mode,
                allow_multiple=False,
                file_types=("数据库备份 (*.db;*.bak)", "所有文件 (*.*)"),
            )
            if not res:
                return {"cancelled": True, "path": ""}
            target = res[0] if isinstance(res, (list, tuple)) else res
            from_dialog = True
        if not target:
            raise ValueError("请选择要恢复的备份文件")
        if self._window is not None and not from_dialog:
            data_dir = os.path.abspath(os.path.dirname(os.path.abspath(_resolve_db_path())))
            abs_target = os.path.abspath(target)
            if os.path.commonpath([data_dir, abs_target]) != data_dir:
                raise ValueError("仅允许直接恢复数据目录内的已知备份，外部文件请通过文件选择器导入")
        restored = restore_database_from_backup(target)
        return {"cancelled": False, "path": restored}

    @_api_action
    def get_receipt_prefs(self) -> dict[str, Any]:
        prefs = load_receipt_prefs()
        qr_path = qr_image_path()
        stamp_path = stamp_image_path()
        sig_path = signature_image_path()
        return {
            "payee_name": prefs.get("payee_name") or "房东",
            "qr_data_uri": _image_file_to_data_uri(qr_path),
            "stamp_data_uri": _image_file_to_data_uri(stamp_path),
            "signature_data_uri": _image_file_to_data_uri(sig_path),
        }

    @_api_action
    def save_payee_name(self, name: str) -> str:
        return save_payee_name(name)

    @_api_action
    def save_signature_data_uri(self, data_uri: str) -> dict[str, Any]:
        text = str(data_uri or "").strip()
        if not text:
            clear_signature_image()
            return {"cleared": True, "path": ""}
        prefix = "data:image/png;base64,"
        if not text.startswith(prefix):
            raise ValueError("电子签名格式无效，请重新手写签名")
        raw = base64.b64decode(text[len(prefix):], validate=True)
        saved = save_signature_png_bytes(raw)
        return {"cleared": False, "path": saved}

    @_api_action
    def upload_receipt_image(self, kind: str, source_path: str | None = None) -> dict[str, Any]:
        target = source_path
        if not target and self._window is not None:
            import webview

            file_dialog = getattr(webview, "FileDialog", None)
            open_mode = file_dialog.OPEN if file_dialog is not None else webview.OPEN_DIALOG
            res = self._window.create_file_dialog(
                open_mode,
                allow_multiple=False,
                file_types=("图片文件 (*.png;*.jpg;*.jpeg;*.gif)",),
            )
            if not res:
                return {"cancelled": True, "path": ""}
            target = res[0] if isinstance(res, (list, tuple)) else res
        if not target:
            raise ValueError("请选择要上传的图片文件")
        saved = install_receipt_image(kind, target)
        return {"cancelled": False, "path": saved}

    @_api_action
    def get_ui_prefs(self) -> dict[str, Any]:
        prefs = load_ui_prefs()
        return {
            "font_size": prefs.get("font_size", "lg"),
        }

    @_api_action
    def save_ui_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        cur = load_ui_prefs()
        if "font_size" in prefs and prefs["font_size"] in ("std", "lg", "xl"):
            cur["font_size"] = prefs["font_size"]
        save_ui_prefs(cur)
        return cur
