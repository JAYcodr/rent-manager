"""出账编排：抄表与账单同事务写入。"""

from __future__ import annotations

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import BILL_STATUS_UNPAID
from rentmgr.domain.norms import _norm_date
from rentmgr.repos.bills import add_bill
from rentmgr.repos.common import _today_iso
from rentmgr.repos.meters import add_meter_reading
from rentmgr.services.hooks import _crash_point


def create_bill_with_optional_reading(
    *,
    room_id: int,
    bill_month: str,
    rent_amount: float = 0.0,
    water_usage: float = 0.0,
    water_fee: float = 0.0,
    electric_usage: float = 0.0,
    electric_fee: float = 0.0,
    other_fee: float = 0.0,
    total_amount: float | None = None,
    due_date: str = "",
    reading_date: str = "",
    prev_water_reading: float | None = None,
    prev_electric_reading: float | None = None,
    current_water_reading: float | None = None,
    current_electric_reading: float | None = None,
    hot_water_usage: float = 0.0,
    hot_water_fee: float = 0.0,
    prev_hot_water_reading: float | None = None,
    current_hot_water_reading: float | None = None,
    rent_start_date: str = "",
    rent_end_date: str = "",
    rent_calc_note: str = "",
    save_meter_reading: bool = False,
    meter_notes: str = "抄表出账",
    meter_replacement: dict | None = None,
    extra_fee_note: str = "",
    conn: object | None = None,
) -> tuple[int | None, int]:
    """同一事务写入可选抄表记录与账单，返回 (reading_id, bill_id)。

    红线：中途失败时抄表与账单一并回滚，避免只留下半截出账数据。
    """
    if conn is not None:
        return _create_bill_on_connection(
            conn,
            room_id=room_id,
            bill_month=bill_month,
            rent_amount=rent_amount,
            water_usage=water_usage,
            water_fee=water_fee,
            electric_usage=electric_usage,
            electric_fee=electric_fee,
            other_fee=other_fee,
            total_amount=total_amount,
            due_date=due_date,
            reading_date=reading_date,
            prev_water_reading=prev_water_reading,
            prev_electric_reading=prev_electric_reading,
            current_water_reading=current_water_reading,
            current_electric_reading=current_electric_reading,
            hot_water_usage=hot_water_usage,
            hot_water_fee=hot_water_fee,
            prev_hot_water_reading=prev_hot_water_reading,
            current_hot_water_reading=current_hot_water_reading,
            rent_start_date=rent_start_date,
            rent_end_date=rent_end_date,
            rent_calc_note=rent_calc_note,
            save_meter_reading=save_meter_reading,
            meter_notes=meter_notes,
            meter_replacement=meter_replacement,
            extra_fee_note=extra_fee_note,
        )
    with get_connection() as owned:
        return _create_bill_on_connection(
            owned,
            room_id=room_id,
            bill_month=bill_month,
            rent_amount=rent_amount,
            water_usage=water_usage,
            water_fee=water_fee,
            electric_usage=electric_usage,
            electric_fee=electric_fee,
            other_fee=other_fee,
            total_amount=total_amount,
            due_date=due_date,
            reading_date=reading_date,
            prev_water_reading=prev_water_reading,
            prev_electric_reading=prev_electric_reading,
            current_water_reading=current_water_reading,
            current_electric_reading=current_electric_reading,
            hot_water_usage=hot_water_usage,
            hot_water_fee=hot_water_fee,
            prev_hot_water_reading=prev_hot_water_reading,
            current_hot_water_reading=current_hot_water_reading,
            rent_start_date=rent_start_date,
            rent_end_date=rent_end_date,
            rent_calc_note=rent_calc_note,
            save_meter_reading=save_meter_reading,
            meter_notes=meter_notes,
            meter_replacement=meter_replacement,
            extra_fee_note=extra_fee_note,
        )


def _create_bill_on_connection(conn, **fields) -> tuple[int | None, int]:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    room_id = fields["room_id"]
    bill_month = fields["bill_month"]
    rent_amount = fields["rent_amount"]
    water_usage = fields["water_usage"]
    water_fee = fields["water_fee"]
    electric_usage = fields["electric_usage"]
    electric_fee = fields["electric_fee"]
    other_fee = fields["other_fee"]
    total_amount = fields["total_amount"]
    due_date = fields["due_date"]
    reading_date = fields["reading_date"]
    prev_water_reading = fields["prev_water_reading"]
    prev_electric_reading = fields["prev_electric_reading"]
    current_water_reading = fields["current_water_reading"]
    current_electric_reading = fields["current_electric_reading"]
    hot_water_usage = fields["hot_water_usage"]
    hot_water_fee = fields["hot_water_fee"]
    prev_hot_water_reading = fields["prev_hot_water_reading"]
    current_hot_water_reading = fields["current_hot_water_reading"]
    rent_start_date = fields["rent_start_date"]
    rent_end_date = fields["rent_end_date"]
    rent_calc_note = fields["rent_calc_note"]
    save_meter_reading = fields["save_meter_reading"]
    meter_notes = fields["meter_notes"]
    meter_replacement = fields["meter_replacement"]
    extra_fee_note = fields["extra_fee_note"]
    reading_id: int | None = None
    resolved_reading_date = ""
    if save_meter_reading:
        # 红线：抄表日必须是实际出账日，禁止回退到未来结算结束日，
        # 否则 get_latest_utility_readings 会把未来假底数当成最新。
        today = _today_iso()
        record_date = str(reading_date or "").strip() or today
        record_date = _norm_date(record_date, "reading_date", required=True)
        if record_date > today:
            raise ValueError(
                f"抄表日期不能是未来日期：{record_date}（今天 {today}）"
            )
        replacement = meter_replacement or {}
        reading_id = add_meter_reading(
            room_id,
            record_date,
            current_water_reading,
            current_electric_reading,
            meter_notes,
            hot_water_reading=current_hot_water_reading,
            conn=conn,
            water_replaced=bool(replacement.get("water_replaced")),
            water_old_final=replacement.get("water_old_final"),
            water_new_start=replacement.get("water_new_start"),
            electric_replaced=bool(replacement.get("electric_replaced")),
            electric_old_final=replacement.get("electric_old_final"),
            electric_new_start=replacement.get("electric_new_start"),
            hot_water_replaced=bool(replacement.get("hot_water_replaced")),
            hot_water_old_final=replacement.get("hot_water_old_final"),
            hot_water_new_start=replacement.get("hot_water_new_start"),
        )
        resolved_reading_date = record_date
        # 崩溃演练：抄表已写入事务、账单尚未写入；强杀后应整单回滚。
        _crash_point("after_meter_before_bill")
    bill_id = add_bill(
        room_id,
        bill_month,
        rent_amount=rent_amount,
        water_usage=water_usage,
        water_fee=water_fee,
        electric_usage=electric_usage,
        electric_fee=electric_fee,
        other_fee=other_fee,
        total_amount=total_amount,
        due_date=due_date,
        status=BILL_STATUS_UNPAID,
        reading_date=resolved_reading_date,
        prev_water_reading=prev_water_reading,
        prev_electric_reading=prev_electric_reading,
        current_water_reading=current_water_reading,
        current_electric_reading=current_electric_reading,
        hot_water_usage=hot_water_usage,
        hot_water_fee=hot_water_fee,
        prev_hot_water_reading=prev_hot_water_reading,
        current_hot_water_reading=current_hot_water_reading,
        rent_start_date=rent_start_date,
        rent_end_date=rent_end_date,
        rent_calc_note=rent_calc_note,
        extra_fee_note=extra_fee_note,
        conn=conn,
    )
    # 崩溃演练：账单与抄表均在未提交事务中；强杀后不得留下半截数据。
    _crash_point("after_bill_before_commit")
    return reading_id, bill_id