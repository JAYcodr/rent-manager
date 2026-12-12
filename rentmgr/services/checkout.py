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
from rentmgr.domain.rent import calculate_period_rent, next_rent_period_for_room
from rentmgr.repos.bills import list_bills
from rentmgr.repos.meters import (
    _raise_if_meter_regression,
    add_meter_reading,
    get_latest_utility_readings,
)
from rentmgr.repos.rooms import get_room, update_room
from rentmgr.services.billing import create_bill_with_optional_reading
from rentmgr.services.hooks import _crash_point
from rentmgr.services.payments import bill_outstanding, record_bill_payment


def _reading(value: Any, field: str) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    number = money_float(value, field)
    if number < 0:
        raise ValueError(f"{field}不能为负数")
    return number


def _utility(
    previous: float | None,
    current: float | None,
    price: Any,
    label: str,
    *,
    replaced: bool = False,
    old_final: float | None = None,
    new_start: float | None = None,
) -> tuple[float, float]:
    if current is None:
        return 0.0, 0.0
    if replaced:
        old_part = quantize_money(0)
        if previous is not None and old_final is not None:
            if old_final < previous:
                raise ValueError(f"{label}旧表最终读数不能小于上期底数")
            old_part = quantize_money(old_final) - quantize_money(previous)
        start_val = 0.0 if new_start is None else new_start
        if current < start_val:
            raise ValueError(f"{label}新表本次读数不能小于新表初始底数")
        new_part = quantize_money(current) - quantize_money(start_val)
        usage = money_float(old_part + new_part, f"{label}用量")
        return usage, calc_utility_fee(usage, price)
    if previous is None:
        return 0.0, 0.0
    if current < previous:
        raise ValueError(f"{label}本次读数不能小于上期底数")
    usage = money_float(quantize_money(current) - quantize_money(previous), f"{label}用量")
    return usage, calc_utility_fee(usage, price)


def _bill_belongs_to_current_tenant(bill: dict[str, Any], room: dict[str, Any]) -> bool:
    """判断一条账单是否属于房间当前在租租客。

    防止换租客后上一任租客的账单周期或未结欠款被算到现任租客头上。
    """
    room_start = str(room.get("start_date") or "").strip()
    room_tenant = str(room.get("tenant_name") or "").strip()
    bill_start = str(bill.get("rent_start_date") or "").strip()
    bill_end = str(bill.get("rent_end_date") or "").strip()
    bill_tenant = str(bill.get("tenant_name") or "").strip()

    if room_tenant and bill_tenant and bill_tenant != room_tenant:
        return False
    if room_start:
        if bill_end and bill_end < room_start:
            return False
        if bill_start and bill_start < room_start and not bill_end:
            return False
        if not bill_start and not bill_end:
            due = str(bill.get("due_date") or "").strip()
            if due and due < room_start:
                return False
    return True


def _latest_rent_end(
    room_id: int,
    room: dict[str, Any] | None = None,
    *,
    before_month: str | None = None,
    bills: list[dict[str, Any]] | None = None,
) -> str:
    all_bills = bills if bills is not None else list_bills(room_id=room_id)
    ends: list[str] = []
    for bill in all_bills:
        if room is not None and not _bill_belongs_to_current_tenant(bill, room):
            continue
        if before_month and str(bill.get("bill_month") or "") >= before_month:
            continue
        rent_end = str(bill.get("rent_end_date") or "").strip()
        if rent_end:
            ends.append(rent_end)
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
    all_room_bills = list_bills(room_id=int(room["id"]))
    tenant_bills = [b for b in all_room_bills if _bill_belongs_to_current_tenant(b, room)]
    last_end = _latest_rent_end(int(room["id"]), room, bills=tenant_bills)
    room_start = str(room.get("start_date") or "").strip()
    has_unperioded_tenant_bill = any(
        not str(b.get("rent_start_date") or "").strip()
        or not str(b.get("rent_end_date") or "").strip()
        for b in tenant_bills
    )
    if last_end:
        candidate = (dt.date.fromisoformat(last_end) + dt.timedelta(days=1)).isoformat()
        start = max(candidate, room_start) if room_start else candidate
    else:
        if has_unperioded_tenant_bill:
            raise ValueError(
                "该房间存在未记录结算周期的历史账单，无法自动判断末期租金起算日。"
                "请先补全历史账单周期或手动核算后再办理退租。"
            )
        if not room_start:
            raise ValueError(
                "该房间未填写起租日且无历史租金周期，无法自动核算末期房租。"
                "请先编辑房间补全起租日后再办理退租。"
            )
        start = room_start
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
    has_reading = any(
        value is not None for value in (water_now, electric_now, hot_now)
    )
    utility_total = sum_money(
        (water_fee, electric_fee, hot_fee), field="total_amount"
    )
    fixed = money_float(room.get("fixed_fee") or 0, "fixed_fee") if create_final else 0.0
    if create_final:
        final_total = sum_money(
            (rent_amount, water_fee, electric_fee, hot_fee, fixed), field="total_amount"
        )
    elif has_reading and utility_total > 0:
        final_total = utility_total
    else:
        final_total = 0.0
    open_bills = [
        bill
        for bill in tenant_bills
        if str(bill.get("status") or "") in BILL_STATUSES_OPEN
    ]
    unpaid = sum_money(
        [bill_outstanding(bill) for bill in open_bills] + ([final_total] if final_total > 0 else []),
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
        "has_reading": has_reading,
        "open_bill_ids": [int(b["id"]) for b in open_bills],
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
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        has_reading = any(
            value is not None
            for value in (preview["water"], preview["electric"], preview["hot_water"])
        )
        if preview["create_final"]:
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
        elif has_reading:
            # P1-5：本月房租已出过账但填了末次水电读数，仍须保存退租抄表，有水电费则单出水电结算单。
            if float(preview["final_total"] or 0) > 0:
                _reading_id, bill_id = create_bill_with_optional_reading(
                    room_id=int(room["id"]),
                    bill_month=preview["checkout_date"][:7],
                    rent_amount=0.0,
                    water_usage=preview["water_usage"],
                    water_fee=preview["water_fee"],
                    electric_usage=preview["electric_usage"],
                    electric_fee=preview["electric_fee"],
                    hot_water_usage=preview["hot_water_usage"],
                    hot_water_fee=preview["hot_water_fee"],
                    other_fee=0.0,
                    total_amount=preview["final_total"],
                    due_date=preview["checkout_date"],
                    reading_date=dt.date.today().isoformat(),
                    prev_water_reading=preview["water_prev"],
                    prev_electric_reading=preview["electric_prev"],
                    current_water_reading=preview["water"],
                    current_electric_reading=preview["electric"],
                    prev_hot_water_reading=preview["hot_prev"],
                    current_hot_water_reading=preview["hot_water"],
                    rent_start_date="",
                    rent_end_date="",
                    rent_calc_note="退租水电结算",
                    save_meter_reading=True,
                    meter_notes="退租抄表",
                    extra_fee_note="",
                    conn=conn,
                )
            else:
                add_meter_reading(
                    int(room["id"]),
                    dt.date.today().isoformat(),
                    preview["water"],
                    preview["electric"],
                    "退租抄表",
                    hot_water_reading=preview["hot_water"],
                    conn=conn,
                )

        # P1-2：押金（扣除清洁/维修扣款后）参与抵扣的未结账单标记为押金抵扣结清，避免退租后被重复催收。
        available_deposit = quantize_money(preview["deposit"]) - quantize_money(preview["deduction_amount"])
        if available_deposit > 0:
            settle_ids = list(preview.get("open_bill_ids") or [])
            if bill_id is not None and int(bill_id) not in settle_ids:
                settle_ids.append(int(bill_id))
            for bid in settle_ids:
                if available_deposit <= 0:
                    break
                row = conn.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
                if row is None:
                    continue
                rem = quantize_money(bill_outstanding(dict(row)), "尚欠")
                if rem <= 0:
                    continue
                offset = rem if available_deposit >= rem else available_deposit
                record_bill_payment(
                    bid,
                    money_float(offset),
                    paid_date=preview["checkout_date"],
                    payment_method="押金抵扣",
                    note="退租押金抵扣",
                    conn=conn,
                )
                available_deposit -= offset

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
    reading_date = dt.date.today().isoformat()
    has_reading = any(
        value is not None for value in (water_reading, electric_reading, hot_reading)
    )
    with get_connection() as conn:
        current = conn.execute(
            "SELECT status FROM rooms WHERE id = ?", (int(room["id"]),)
        ).fetchone()
        if current is None:
            raise ValueError("房源不存在")
        if str(current["status"] or "") != ROOM_STATUS_VACANT:
            raise ValueError("只有空置房源可以办理新租客入住")
        if has_reading:
            _raise_if_meter_regression(
                conn,
                room_id=int(room["id"]),
                record_date=reading_date,
                water_reading=water_reading,
                electric_reading=electric_reading,
                hot_water_reading=hot_reading,
            )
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
            conn=conn,
        )
        # 崩溃演练：房源已改为在租、底数尚未写入；失败后应整单回滚。
        _crash_point("after_move_in_before_reading")
        if has_reading:
            add_meter_reading(
                int(room["id"]),
                reading_date,
                water_reading,
                electric_reading,
                "新租客入住底数",
                hot_water_reading=hot_reading,
                conn=conn,
            )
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
            with get_connection() as conn:
                if not conn.in_transaction:
                    conn.execute("BEGIN IMMEDIATE")
                room_row = conn.execute(
                    "SELECT * FROM rooms WHERE id = ?", (room_id,)
                ).fetchone()
                room_cur = dict(room_row) if room_row is not None else None
                if room_cur is None or room_cur.get("status") != ROOM_STATUS_RENTED:
                    raise ValueError("房源不在租")
                label = str(room_cur.get("room_no") or room_id)
                existing_row = conn.execute(
                    "SELECT id FROM bills WHERE room_id = ? AND bill_month = ? LIMIT 1",
                    (room_id, month),
                ).fetchone()
                if existing_row is not None:
                    skipped.append({"room_no": label, "reason": "本月已有账单"})
                    continue
                room_bills = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM bills WHERE room_id = ?", (room_id,)
                    ).fetchall()
                ]
                start, end = _batch_period(room_cur, month, bills=room_bills)
                preview = _batch_amounts(room_cur, start, end, row)
                has_reading = any(
                    preview[key] is not None for key in ("water", "electric", "hot_water")
                )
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
                    due_date=str(room_cur.get("next_pay_date") or end),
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
                    extra_fee_note=str(room_cur.get("fixed_fee_note") or ""),
                    conn=conn,
                )
                done.append({"room_no": label, "bill_id": bill_id, "total": preview["total"]})
        except Exception as exc:
            skipped.append({"room_no": label, "reason": str(exc)})
    return {"done": done, "skipped": skipped, "total": len(rows)}


def _batch_period(
    room: dict, month: str, *, bills: list[dict[str, Any]] | None = None
) -> tuple[str, str]:
    pay = str(room.get("next_pay_date") or room.get("start_date") or "")
    day = int(pay[8:10]) if len(pay) >= 10 and pay[8:10].isdigit() else 1
    start_str = str(room.get("start_date") or "")
    if len(start_str) >= 10 and start_str[8:10].isdigit():
        start_day = int(start_str[8:10])
        if start_day > day and day in (28, 29, 30):
            day = start_day
    from rentmgr.repos.rooms import pay_cycle_months

    prev_end = _latest_rent_end(
        int(room["id"]), room, before_month=month, bills=bills
    )
    return next_rent_period_for_room(month, day, pay_cycle_months(room), prev_rent_end=prev_end)


def _batch_amounts(room: dict, start: str, end: str, row: dict[str, Any]) -> dict[str, Any]:
    latest = get_latest_utility_readings(int(room["id"]))
    water_prev = None if latest["water"] is None else latest["water"]["reading"]
    electric_prev = None if latest["electric"] is None else latest["electric"]["reading"]
    hot_prev = None if latest["hot_water"] is None else latest["hot_water"]["reading"]
    water = _reading(row.get("water"), "水表读数")
    electric = _reading(row.get("electric"), "电表读数")
    hot = _reading(row.get("hot_water"), "热水表读数")
    rep = row.get("meter_replacement") if isinstance(row.get("meter_replacement"), dict) else {}
    water_usage, water_fee = _utility(
        water_prev,
        water,
        room.get("water_price") or 0,
        "冷水",
        replaced=bool(rep.get("water_replaced")),
        old_final=_reading(rep.get("water_old_final"), "冷水旧表终值"),
        new_start=_reading(rep.get("water_new_start"), "冷水新表底数"),
    )
    electric_usage, electric_fee = _utility(
        electric_prev,
        electric,
        room.get("electric_price") or 0,
        "电",
        replaced=bool(rep.get("electric_replaced")),
        old_final=_reading(rep.get("electric_old_final"), "电旧表终值"),
        new_start=_reading(rep.get("electric_new_start"), "电新表底数"),
    )
    hot_usage, hot_fee = _utility(
        hot_prev,
        hot,
        room.get("hot_water_price") or 0,
        "热水",
        replaced=bool(rep.get("hot_water_replaced")),
        old_final=_reading(rep.get("hot_water_old_final"), "热水旧表终值"),
        new_start=_reading(rep.get("hot_water_new_start"), "热水新表底数"),
    )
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
