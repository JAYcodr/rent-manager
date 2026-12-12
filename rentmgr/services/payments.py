"""账单收款状态变更。

应收仍是账单的 total_amount。累计已收记在 paid_amount，抹零记在 waive_amount，
都不改房租、水电分项。尚欠 = 应收 − 已收 − 抹零。
"""

from __future__ import annotations

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import (
    BILL_STATUS_PAID,
    BILL_STATUS_PARTIAL,
    BILL_STATUS_UNPAID,
    PAYMENT_METHODS,
)
from rentmgr.domain.money import money_float, quantize_money
from rentmgr.domain.norms import _clean_text, _norm_date, _norm_id
from rentmgr.repos.bills import get_bill, update_bill
from rentmgr.repos.common import _today_iso
from rentmgr.services.hooks import _crash_point


def bill_outstanding(bill: dict) -> float:
    """账单尚欠。已收齐时为 0，不会出现负数。"""
    total = quantize_money(bill.get("total_amount") or 0, "total_amount")
    paid = quantize_money(bill.get("paid_amount") or 0, "paid_amount")
    waived = quantize_money(bill.get("waive_amount") or 0, "waive_amount")
    left = total - paid - waived
    if left < 0:
        return 0.0
    return float(left)


def _norm_method(value: str | None) -> str:
    text = _clean_text(value)
    if not text:
        return "未注明"
    if text not in PAYMENT_METHODS and text != "未注明":
        raise ValueError(
            "收款方式只能是 " + "/".join(PAYMENT_METHODS) + "，或留空。"
        )
    return text


def record_bill_payment(
    bill_id: int,
    amount: float,
    paid_date: str | None = None,
    payment_method: str | None = None,
) -> dict:
    """登记一笔收款。金额必须大于 0，且不能超过尚欠。收齐后状态变为已收。"""
    bill_id = _norm_id(bill_id, "bill_id")
    pay = quantize_money(amount, "收款金额")
    if pay <= 0:
        raise ValueError("收款金额必须大于 0")
    paid = _norm_date(paid_date, "paid_date", required=True) if paid_date else _today_iso()
    method = _norm_method(payment_method)
    bill = get_bill(bill_id)
    if bill is None:
        raise ValueError("账单不存在")
    if str(bill.get("status") or "") == BILL_STATUS_PAID:
        raise ValueError("该账单已经收齐")
    left = quantize_money(bill_outstanding(bill), "尚欠")
    if pay > left:
        raise ValueError(f"收款金额不能超过尚欠 {left}")
    new_paid = quantize_money(bill.get("paid_amount") or 0, "paid_amount") + pay
    waived = quantize_money(bill.get("waive_amount") or 0, "waive_amount")
    total = quantize_money(bill.get("total_amount") or 0, "total_amount")
    settled = new_paid + waived >= total
    status = BILL_STATUS_PAID if settled else BILL_STATUS_PARTIAL
    with get_connection() as conn:
        _crash_point("before_mark_paid_write")
        conn.execute(
            """
            UPDATE bills
            SET status = ?, paid_date = ?, paid_amount = ?, payment_method = ?
            WHERE id = ?
            """,
            (status, paid, money_float(new_paid), method, bill_id),
        )
        _crash_point("after_mark_paid_before_commit")
    updated = get_bill(bill_id) or {}
    return updated


def waive_bill_amount(bill_id: int, amount: float) -> dict:
    """抹零。只增加 waive_amount，不改房租、水电分项和应收合计。"""
    bill_id = _norm_id(bill_id, "bill_id")
    waive = quantize_money(amount, "抹零金额")
    if waive <= 0:
        raise ValueError("抹零金额必须大于 0")
    bill = get_bill(bill_id)
    if bill is None:
        raise ValueError("账单不存在")
    if str(bill.get("status") or "") == BILL_STATUS_PAID:
        raise ValueError("已收齐的账单不能再抹零")
    left = quantize_money(bill_outstanding(bill), "尚欠")
    if waive > left:
        raise ValueError(f"抹零金额不能超过尚欠 {left}")
    new_waive = quantize_money(bill.get("waive_amount") or 0, "waive_amount") + waive
    paid = quantize_money(bill.get("paid_amount") or 0, "paid_amount")
    total = quantize_money(bill.get("total_amount") or 0, "total_amount")
    settled = paid + new_waive >= total
    if settled:
        status = BILL_STATUS_PAID
    elif paid > 0:
        status = BILL_STATUS_PARTIAL
    else:
        status = BILL_STATUS_UNPAID
    paid_date = str(bill.get("paid_date") or "")
    if settled and not paid_date:
        paid_date = _today_iso()
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE bills
            SET status = ?, paid_date = ?, waive_amount = ?
            WHERE id = ?
            """,
            (status, paid_date, money_float(new_waive), bill_id),
        )
    return get_bill(bill_id) or {}


def mark_bill_paid(bill_id: int, paid_date: str | None = None) -> bool:
    """把账单尚欠一次收齐。paid_date 为空时默认今天。已收齐则直接成功。"""
    bill_id = _norm_id(bill_id, "bill_id")
    bill = get_bill(bill_id)
    if bill is None:
        return False
    if str(bill.get("status") or "") == BILL_STATUS_PAID:
        return True
    left = bill_outstanding(bill)
    if left <= 0:
        update_bill(bill_id, status=BILL_STATUS_PAID, paid_date=paid_date or _today_iso())
        return True
    record_bill_payment(
        bill_id,
        left,
        paid_date=paid_date,
        payment_method=str(bill.get("payment_method") or "") or "未注明",
    )
    return True


def mark_bill_unpaid(bill_id: int) -> bool:
    """撤销这张账单上的全部收款和抹零，回到未收。不自动改下次交租日。"""
    return update_bill(bill_id, status=BILL_STATUS_UNPAID, paid_date="")


def remember_pay_advance(
    bill_id: int, previous_next_pay_date: str, advanced_next_pay_date: str
) -> None:
    """记下这次顺延前和顺延后的下次交租日，供撤销顺延。"""
    bill_id = _norm_id(bill_id, "bill_id")
    previous = _norm_date(previous_next_pay_date, "pay_advance_from")
    advanced = _norm_date(advanced_next_pay_date, "pay_advance_to")
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE bills
            SET pay_advanced = 1, pay_advance_from = ?, pay_advance_to = ?
            WHERE id = ?
            """,
            (previous, advanced, bill_id),
        )


def clear_pay_advance(bill_id: int) -> None:
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE bills
            SET pay_advanced = 0, pay_advance_from = '', pay_advance_to = ''
            WHERE id = ?
            """,
            (bill_id,),
        )
