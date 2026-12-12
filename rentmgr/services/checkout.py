"""退租结算、新租客入住、批量出账。

末期房租走 calculate_period_rent，水电费走 calc_utility_fee。
应退 = 押金 − 未结账单尚欠合计 − 清洁/维修扣款。结果可以为负，表示租客还应补钱。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import BILL_STATUSES_OPEN, ROOM_STATUS_RENTED, ROOM_STATUS_VACANT
from rentmgr.domain.money import calc_utility_fee, money_float, quantize_money, sum_money
from rentmgr.domain.norms import _norm_date, _norm_id, _norm_month
from rentmgr.domain.rent import calculate_period_rent
from rentmgr.repos.bills import list_bills
from rentmgr.repos.meters import (
    _raise_if_meter_regression,
    add_meter_reading,
    get_latest_utility_readings,
)
from rentmgr.repos.rooms import get_room, update_room
from rentmgr.services.billing import create_bill_with_optional_reading
from rentmgr.services.payments import bill_outstanding


def _reading(value: Any, field: str) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    number = money_float(value, field)
    if number < 0:
        raise ValueError(f"{field}不能为负数")
    return number


def _utility(previous: float | None, current: float | None, price: Any, label: str) -> tuple[float, float]:
    if current is None or previous is None:
        return 0.0, 0.0
    if current < previous:
        raise ValueError(f"{label}本次读数不能小于上期底数")
    usage = money_float(quantize_money(current) - quantize_money(previous), f"{label}用量")
    return usage, calc_utility_fee(usage, price)


def _latest_rent_end(room_id: int) -> str:
    bills = list_bills(room_id=room_id)
    ends = [
        str(bill.get("rent_end_date") or "")
        for bill in bills
        if str(bill.get("rent_end_date") or "")
    ]
    return max(ends) if ends else ""


def preview_checkout(
    room_id: int,
    checkout_date: str,
    water: Any = None,
    electric: Any = None,
    hot_water: Any = None,
    deduction_amount: Any = 0,
    deduction_note: str = "",
) -> dict[str, Any]:
    room = get_room(_norm_id(room_id, "room_id"))
    if room is None:
        raise ValueError("房源不存在")
    if room.get("status") != ROOM_STATUS_RENTED:
        raise ValueError("只有在租房源可以办理退租")
    end = _norm_date(checkout_date, "checkout_date", required=True)
    last_end = _latest_rent_end(int(room["id"]))
    if last_end:
        start = (dt.date.fromisoformat(last_end) + dt.timedelta(days=1)).isoformat()
    else:
        start = str(room.get("start_date") or "") or end
    create_final = start <= end
    rent_amount = 0.0
    rent_note = ""
    if create_final:
        rent = calculate_period_rent(room.get("monthly_rent") or 0, start, end)
        rent_amount = float(rent["rent_amount"])
        rent_note = str(rent["calc_note"])
    latest = get_latest_utility_readings(int(room["id"]))
    water_prev = None if latest["water"] is None else latest["water"]["reading"]
    electric_prev = None if latest["electric"] is None else latest["electric"]["reading"]
    hot_prev = None if latest["hot_water"] is None else latest["hot_water"]["reading"]
    water_now = _reading(water, "水表读数")
    electric_now = _reading(electric, "电表读数")
    hot_now = _reading(hot_water, "热水表读数")
    water_usage, water_fee = _utility(water_prev, water_now, room.get("water_price") or 0, "冷水")
    electric_usage, electric_fee = _utility(
        electric_prev, electric_now, room.get("electric_price") or 0, "电"
    )
    hot_usage, hot_fee = _utility(hot_prev, hot_now, room.get("hot_water_price") or 0, "热水")
    fixed = money_float(room.get("fixed_fee") or 0, "fixed_fee") if create_final else 0.0
    final_total = sum_money(
        (rent_amount, water_fee, electric_fee, hot_fee, fixed), field="total_amount"
    ) if create_final else 0.0
    open_bills = [
        bill
        for bill in list_bills(room_id=int(room["id"]))
        if str(bill.get("status") or "") in BILL_STATUSES_OPEN
    ]
    unpaid = sum_money(
        [bill_outstanding(bill) for bill in open_bills] + ([final_total] if create_final else []),
        field="unpaid_amount",
    )
    deposit = money_float(room.get("deposit") or 0, "deposit")
    deduction = money_float(deduction_amount or 0, "扣款")
    if deduction < 0:
        raise ValueError("扣款不能为负数")
    refund = money_float(
        quantize_money(deposit) - quantize_money(unpaid) - quantize_money(deduction),
        "应退",
    )
    return {
        "room": room,
        "checkout_date": end,
        "rent_start": start if create_final else "",
        "rent_end": end if create_final else "",
        "rent_amount": rent_amount,
        "rent_calc_note": rent_note,
        "water_prev": water_prev,
        "electric_prev": electric_prev,
        "hot_prev": hot_prev,
        "water": water_now,
        "electric": electric_now,
        "hot_water": hot_now,
        "water_usage": water_usage,
        "water_fee": water_fee,
        "electric_usage": electric_usage,
        "electric_fee": electric_fee,
        "hot_water_usage": hot_usage,
        "hot_water_fee": hot_fee,
        "fixed_fee": fixed,
        "final_total": final_total,
        "create_final": create_final,
        "unpaid_amount": unpaid,
        "deposit": deposit,
        "deduction_amount": deduction,
        "deduction_note": str(deduction_note or "").strip(),
        "refund_amount": refund,
    }


def checkout_room(
    room_id: int,
    checkout_date: str,
    water: Any = None,
    electric: Any = None,
    hot_water: Any = None,
    deduction_amount: Any = 0,
    deduction_note: str = "",
) -> dict[str, Any]:
    preview = preview_checkout(
        room_id, checkout_date, water, electric, hot_water, deduction_amount, deduction_note
    )
    room = preview["room"]
    bill_id = None
    created = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection() as conn:
        if preview["create_final"]:
            has_reading = any(
                value is not None
                for value in (preview["water"], preview["electric"], preview["hot_water"])
            )
            _reading_id, bill_id = create_bill_with_optional_reading(
                room_id=int(room["id"]),
                bill_month=preview["checkout_date"][:7],
                rent_amount=preview["rent_amount"],
                water_usage=preview["water_usage"],
                water_fee=preview["water_fee"],
                electric_usage=preview["electric_usage"],
                electric_fee=preview["electric_fee"],
                hot_water_usage=preview["hot_water_usage"],
                hot_water_fee=preview["hot_water_fee"],
                other_fee=preview["fixed_fee"],
                total_amount=preview["final_total"],
                due_date=preview["checkout_date"],
                reading_date=dt.date.today().isoformat() if has_reading else "",
                prev_water_reading=preview["water_prev"],
                prev_electric_reading=preview["electric_prev"],
                current_water_reading=preview["water"],
                current_electric_reading=preview["electric"],
                prev_hot_water_reading=preview["hot_prev"],
                current_hot_water_reading=preview["hot_water"],
                rent_start_date=preview["rent_start"],
                rent_end_date=preview["rent_end"],
                rent_calc_note=preview["rent_calc_note"],
                save_meter_reading=has_reading,
                meter_notes="退租抄表",
                extra_fee_note=str(room.get("fixed_fee_note") or ""),
                conn=conn,
            )
        cursor = conn.execute(
            """
            INSERT INTO settlements (
                room_id, tenant_name, checkout_date, deposit, unpaid_amount,
                deduction_amount, deduction_note, refund_amount, final_bill_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(room["id"]),
                str(room.get("tenant_name") or ""),
                preview["checkout_date"],
                preview["deposit"],
                preview["unpaid_amount"],
                preview["deduction_amount"],
                preview["deduction_note"],
                preview["refund_amount"],
                bill_id,
                created,
            ),
        )
        settlement_id = int(cursor.lastrowid)
        update_room(int(room["id"]), status=ROOM_STATUS_VACANT, conn=conn)
    preview["settlement_id"] = settlement_id
    preview["final_bill_id"] = bill_id
    return preview


def move_in_tenant(
    room_id: int,
    tenant_name: str,
    phone: str = "",
    monthly_rent: Any = 0,
    deposit: Any = 0,
    start_date: str = "",
    end_date: str = "",
    next_pay_date: str = "",
    water: Any = None,
    electric: Any = None,
    hot_water: Any = None,
) -> dict:
    room = get_room(_norm_id(room_id, "room_id"))
    if room is None:
        raise ValueError("房源不存在")
    if room.get("status") != ROOM_STATUS_VACANT:
        raise ValueError("只有空置房源可以办理新租客入住")
    name = str(tenant_name or "").strip()
    if not name:
        raise ValueError("新租客姓名不能为空")
    start = _norm_date(start_date, "start_date", required=True)
    water_reading = _reading(water, "水表底数")
    electric_reading = _reading(electric, "电表底数")
    hot_reading = _reading(hot_water, "热水表底数")
    if any(value is not None for value in (water_reading, electric_reading, hot_reading)):
        with get_connection() as conn:
            _raise_if_meter_regression(
                conn,
                room_id=int(room["id"]),
                record_date=dt.date.today().isoformat(),
                water_reading=water_reading,
                electric_reading=electric_reading,
                hot_water_reading=hot_reading,
            )
    previous = {
        "tenant_name": room.get("tenant_name") or "",
        "phone": room.get("phone") or "",
        "monthly_rent": room.get("monthly_rent") or 0,
        "deposit": room.get("deposit") or 0,
        "start_date": room.get("start_date") or "",
        "end_date": room.get("end_date") or "",
        "next_pay_date": room.get("next_pay_date") or "",
        "status": room.get("status") or ROOM_STATUS_VACANT,
    }
    update_room(
        int(room["id"]),
        tenant_name=name,
        phone=str(phone or "").strip(),
        monthly_rent=monthly_rent,
        deposit=deposit,
        start_date=start,
        end_date=end_date,
        next_pay_date=next_pay_date or start,
        status=ROOM_STATUS_RENTED,
    )
    if any(value is not None for value in (water_reading, electric_reading, hot_reading)):
        try:
            add_meter_reading(
                int(room["id"]),
                dt.date.today().isoformat(),
                water_reading,
                electric_reading,
                "新租客入住底数",
                hot_water_reading=hot_reading,
            )
        except Exception:
            update_room(int(room["id"]), **previous)
            raise
    updated = get_room(int(room["id"])) or {}
    return updated


def batch_create_bills(bill_month: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按行生成账单。每行：room_id、water、electric、hot_water。

    已有同月账单的房源跳过，不改已有金额。单行失败不影响已经成功的行，结果里写明原因。
    """
    month = _norm_month(bill_month)
    done: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        room_id = int(row["room_id"])
        room = get_room(room_id)
        label = str((room or {}).get("room_no") or room_id)
        try:
            if room is None or room.get("status") != ROOM_STATUS_RENTED:
                raise ValueError("房源不在租")
            existing = list_bills(room_id=room_id, bill_month=month)
            if existing:
                skipped.append({"room_no": label, "reason": "本月已有账单"})
                continue
            start, end = _batch_period(room, month)
            preview = _batch_amounts(room, start, end, row)
            has_reading = any(preview[key] is not None for key in ("water", "electric", "hot_water"))
            _rid, bill_id = create_bill_with_optional_reading(
                room_id=room_id,
                bill_month=month,
                rent_amount=preview["rent_amount"],
                water_usage=preview["water_usage"],
                water_fee=preview["water_fee"],
                electric_usage=preview["electric_usage"],
                electric_fee=preview["electric_fee"],
                hot_water_usage=preview["hot_water_usage"],
                hot_water_fee=preview["hot_water_fee"],
                other_fee=preview["other_fee"],
                total_amount=preview["total"],
                due_date=str(room.get("next_pay_date") or end),
                reading_date=dt.date.today().isoformat() if has_reading else "",
                prev_water_reading=preview["water_prev"],
                prev_electric_reading=preview["electric_prev"],
                current_water_reading=preview["water"],
                current_electric_reading=preview["electric"],
                prev_hot_water_reading=preview["hot_prev"],
                current_hot_water_reading=preview["hot_water"],
                rent_start_date=start,
                rent_end_date=end,
                rent_calc_note=preview["rent_calc_note"],
                save_meter_reading=has_reading,
                meter_notes="批量抄表出账",
                extra_fee_note=str(room.get("fixed_fee_note") or ""),
            )
            done.append({"room_no": label, "bill_id": bill_id, "total": preview["total"]})
        except Exception as exc:
            skipped.append({"room_no": label, "reason": str(exc)})
    return {"done": done, "skipped": skipped, "total": len(rows)}


def _batch_period(room: dict, month: str) -> tuple[str, str]:
    from rentmgr.domain.rent import default_rent_period_for_pay_day

    pay = str(room.get("next_pay_date") or room.get("start_date") or "")
    day = int(pay[8:10]) if len(pay) >= 10 and pay[8:10].isdigit() else 1
    from rentmgr.repos.rooms import pay_cycle_months

    return default_rent_period_for_pay_day(month, day, pay_cycle_months(room))


def _batch_amounts(room: dict, start: str, end: str, row: dict[str, Any]) -> dict[str, Any]:
    latest = get_latest_utility_readings(int(room["id"]))
    water_prev = None if latest["water"] is None else latest["water"]["reading"]
    electric_prev = None if latest["electric"] is None else latest["electric"]["reading"]
    hot_prev = None if latest["hot_water"] is None else latest["hot_water"]["reading"]
    water = _reading(row.get("water"), "水表读数")
    electric = _reading(row.get("electric"), "电表读数")
    hot = _reading(row.get("hot_water"), "热水表读数")
    water_usage, water_fee = _utility(water_prev, water, room.get("water_price") or 0, "冷水")
    electric_usage, electric_fee = _utility(
        electric_prev, electric, room.get("electric_price") or 0, "电"
    )
    hot_usage, hot_fee = _utility(hot_prev, hot, room.get("hot_water_price") or 0, "热水")
    rent = calculate_period_rent(room.get("monthly_rent") or 0, start, end)
    other = money_float(room.get("fixed_fee") or 0, "fixed_fee")
    total = sum_money(
        (rent["rent_amount"], water_fee, electric_fee, hot_fee, other),
        field="total_amount",
    )
    return {
        "water_prev": water_prev,
        "electric_prev": electric_prev,
        "hot_prev": hot_prev,
        "water": water,
        "electric": electric,
        "hot_water": hot,
        "water_usage": water_usage,
        "water_fee": water_fee,
        "electric_usage": electric_usage,
        "electric_fee": electric_fee,
        "hot_water_usage": hot_usage,
        "hot_water_fee": hot_fee,
        "rent_amount": float(rent["rent_amount"]),
        "rent_calc_note": str(rent["calc_note"]),
        "other_fee": other,
        "total": total,
    }
