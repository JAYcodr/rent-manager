"""账单收款状态变更。

应收仍是账单的 total_amount。累计已收记在 paid_amount，抹零记在 waive_amount，
都不改房租、水电分项。尚欠 = 应收 − 已收 − 抹零。
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import (
    BILL_STATUS_PAID,
    BILL_STATUS_PARTIAL,
    BILL_STATUS_UNPAID,
    PAYMENT_METHODS,
)
from rentmgr.domain.money import money_float, quantize_money, sum_money
from rentmgr.domain.norms import _clean_text, _norm_date, _norm_id
from rentmgr.repos.bills import get_bill, update_bill
from rentmgr.repos.common import _fetch_all, _fetch_one, _today_iso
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


_PAYMENT_METHOD_ALIASES = {
    "银行转账": "转账",
    "银行卡": "转账",
}
_INTERNAL_PAYMENT_METHODS = ("未注明", "押金抵扣")


def _norm_method(value: str | None) -> str:
    text = _clean_text(value)
    if not text:
        return "未注明"
    text = _PAYMENT_METHOD_ALIASES.get(text, text)
    if text not in PAYMENT_METHODS and text not in _INTERNAL_PAYMENT_METHODS:
        raise ValueError(
            "收款方式只能是 " + "/".join(PAYMENT_METHODS) + "，或留空。"
        )
    return text


def record_bill_payment(
    bill_id: int,
    amount: float,
    paid_date: str | None = None,
    payment_method: str | None = None,
    *,
    note: str = "",
    conn: sqlite3.Connection | None = None,
) -> dict:
    """登记一笔收款（事务内校验尚欠与更新，同时写入不可变收款流水）。"""
    bill_id = _norm_id(bill_id, "bill_id")
    pay = quantize_money(amount, "收款金额")
    if pay <= 0:
        raise ValueError("收款金额必须大于 0")
    paid = _norm_date(paid_date, "paid_date", required=True) if paid_date else _today_iso()
    method = _norm_method(payment_method)
    note_text = _clean_text(note)
    created_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _run(active_conn: sqlite3.Connection) -> dict:
        if not active_conn.in_transaction:
            active_conn.execute("BEGIN IMMEDIATE")
        bill = _fetch_one(active_conn, "SELECT * FROM bills WHERE id = ?", (bill_id,))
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
        _crash_point("before_mark_paid_write")
        active_conn.execute(
            """
            UPDATE bills
            SET status = ?, paid_date = ?, paid_amount = ?, payment_method = ?
            WHERE id = ?
            """,
            (status, paid, money_float(new_paid), method, bill_id),
        )
        active_conn.execute(
            """
            INSERT INTO bill_payments (
                bill_id, amount, paid_date, payment_method, note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (bill_id, money_float(pay), paid, method, note_text, created_at),
        )
        _crash_point("after_mark_paid_before_commit")
        return _fetch_one(active_conn, "SELECT * FROM bills WHERE id = ?", (bill_id,)) or {}

    if conn is not None:
        return _run(conn)
    with get_connection() as owned:
        return _run(owned)


def waive_bill_amount(
    bill_id: int,
    amount: float,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """抹零（事务内校验尚欠与更新）。只增加 waive_amount，不改房租、水电分项和应收合计。"""
    bill_id = _norm_id(bill_id, "bill_id")
    waive = quantize_money(amount, "抹零金额")
    if waive <= 0:
        raise ValueError("抹零金额必须大于 0")

    def _run(active_conn: sqlite3.Connection) -> dict:
        if not active_conn.in_transaction:
            active_conn.execute("BEGIN IMMEDIATE")
        bill = _fetch_one(active_conn, "SELECT * FROM bills WHERE id = ?", (bill_id,))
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
        active_conn.execute(
            """
            UPDATE bills
            SET status = ?, paid_date = ?, waive_amount = ?
            WHERE id = ?
            """,
            (status, paid_date, money_float(new_waive), bill_id),
        )
        return _fetch_one(active_conn, "SELECT * FROM bills WHERE id = ?", (bill_id,)) or {}

    if conn is not None:
        return _run(conn)
    with get_connection() as owned:
        return _run(owned)


def list_bill_payments(
    *,
    bill_id: int | None = None,
    date_prefix: str | None = None,
) -> list[dict[str, Any]]:
    """查询收款流水列表。"""
    sql = "SELECT * FROM bill_payments"
    conditions: list[str] = []
    params: list[Any] = []
    if bill_id is not None:
        conditions.append("bill_id = ?")
        params.append(_norm_id(bill_id, "bill_id"))
    if date_prefix:
        conditions.append("paid_date LIKE ?")
        params.append(f"{date_prefix}%")
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY paid_date DESC, id DESC"
    with get_connection() as conn:
        return _fetch_all(conn, sql, tuple(params))


def collected_amount_for_period(date_prefix: str) -> float:
    """按实际收款日期前缀（YYYY 或 YYYY-MM）统计实收合计（基于不可变收款流水）。

    对直接写 bills 表但无流水的遗留记录做差额兜底，确保统计既不漏数也不被后续收款回溯改写。
    """
    prefix = str(date_prefix or "").strip()
    if not prefix:
        return 0.0
    parts: list[float] = []
    with get_connection() as conn:
        # 押金抵扣不是当期现金收入，不计入「已收」；它只用于账单结清。
        pay_rows = conn.execute(
            "SELECT amount FROM bill_payments "
            "WHERE paid_date LIKE ? AND payment_method <> '押金抵扣'",
            (f"{prefix}%",),
        ).fetchall()
        for row in pay_rows:
            amt = float(row["amount"] or 0)
            if amt > 0:
                parts.append(amt)

        # 兜底：若某账单的 paid_amount 大于其流水总和（例如直接 SQL 导入的记录），
        # 将未入流水的差额按账单 paid_date（缺省时按 bill_month）归集。
        fallback_rows = conn.execute(
            """
            SELECT b.paid_amount, b.paid_date, b.bill_month,
                   COALESCE((SELECT SUM(p.amount) FROM bill_payments AS p WHERE p.bill_id = b.id), 0) AS logged_sum
            FROM bills AS b
            WHERE b.paid_amount > 0
            """
        ).fetchall()
        for row in fallback_rows:
            diff = money_float(
                quantize_money(row["paid_amount"] or 0) - quantize_money(row["logged_sum"] or 0)
            )
            if diff <= 0:
                continue
            pdate = str(row["paid_date"] or "").strip()
            ref = pdate if pdate else str(row["bill_month"] or "").strip()
            if ref.startswith(prefix):
                parts.append(diff)
    return money_float(sum_money(parts, field="collected"))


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
    """撤销这张账单上的全部收款、流水和抹零，回到未收。不自动改下次交租日。"""
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute("SELECT id FROM bills WHERE id = ?", (bill_id,)).fetchone()
        if exists is None:
            return False
        conn.execute("DELETE FROM bill_payments WHERE bill_id = ?", (bill_id,))
        conn.execute(
            """
            UPDATE bills
            SET status = ?, paid_date = '', paid_amount = 0, waive_amount = 0,
                payment_method = '', pay_advanced = 0, pay_advance_from = '', pay_advance_to = ''
            WHERE id = ?
            """,
            (BILL_STATUS_UNPAID, bill_id),
        )
        return True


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
