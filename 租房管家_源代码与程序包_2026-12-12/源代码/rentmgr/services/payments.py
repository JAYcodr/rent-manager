"""账单收款状态变更。"""

from __future__ import annotations

from rentmgr.db.connection import get_connection
from rentmgr.domain.constants import BILL_STATUS_PAID, BILL_STATUS_UNPAID
from rentmgr.domain.norms import _norm_date, _norm_id
from rentmgr.repos.bills import update_bill
from rentmgr.repos.common import _today_iso
from rentmgr.services.hooks import _crash_point


def mark_bill_paid(bill_id: int, paid_date: str | None = None) -> bool:
    """把账单标记为已收；paid_date 为空时默认今天。"""
    paid = _norm_date(paid_date, "paid_date", required=True) if paid_date else _today_iso()
    bill_id = _norm_id(bill_id, "bill_id")
    with get_connection() as conn:
        _crash_point("before_mark_paid_write")
        cursor = conn.execute(
            "UPDATE bills SET status = ?, paid_date = ? WHERE id = ?",
            (BILL_STATUS_PAID, paid, bill_id),
        )
        _crash_point("after_mark_paid_before_commit")
        return cursor.rowcount > 0


def mark_bill_unpaid(bill_id: int) -> bool:
    """把账单改回未收，并清空实收日期。"""
    return update_bill(bill_id, status=BILL_STATUS_UNPAID, paid_date="")