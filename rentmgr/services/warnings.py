"""启动预警编排（门面 re-export）。"""

from __future__ import annotations

from typing import Any

from rentmgr.repos.bills import list_bills
from rentmgr.repos.reminders import get_startup_warnings
from rentmgr.domain.constants import BILL_STATUSES_OPEN

__all__ = ["get_startup_warnings", "split_home_warnings"]


def split_home_warnings(warnings: dict[str, Any]) -> dict[str, Any]:
    """把首页提醒拆成「该收款」和「该出账」，同一套房只出现在一边。

    该收款：已经出了账、还没收到钱的账单。
    该出账：交租日快到了或已过，但这套房当前没有未收账单。
    已经出账但还没到期、因而不在「即将到期未收」里的，也不再放进该出账，
    避免房东对同一套房又去出一张账。
    """
    collect_bills = list(warnings.get("overdue_bills") or []) + list(
        warnings.get("due_soon_bills") or []
    )
    unpaid_room_ids = {
        int(row["room_id"])
        for row in list_bills()
        if row.get("room_id") is not None
        and str(row.get("status") or "") in BILL_STATUSES_OPEN
    }
    issue_rooms = [
        row
        for row in (warnings.get("upcoming_pay_rooms") or [])
        if int(row["id"]) not in unpaid_room_ids
    ]
    return {
        "collect_bills": collect_bills,
        "issue_rooms": issue_rooms,
        "expiring_contracts": list(warnings.get("expiring_contracts") or []),
        "pending_count": len(collect_bills) + len(issue_rooms)
        + len(warnings.get("expiring_contracts") or []),
    }