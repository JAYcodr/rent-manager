"""一键续签。只拉长合同到期日，不改月租、押金和已有账单。"""

from __future__ import annotations

import datetime as dt

from rentmgr.domain.constants import ROOM_STATUS_RENTED
from rentmgr.repos.rooms import get_room, update_room
from rentmgr.ui.formatters import add_months


def renew_room(room_id: int, months: int = 12) -> dict:
    """把在租房源的合同到期日顺延 months 个月。

    已有到期日时从该日顺延；没有到期日时从今天顺延。
    月租、押金、下次交租日和历史账单都不改。
    """
    room = get_room(room_id)
    if room is None:
        raise ValueError("房源不存在")
    if str(room.get("status") or "") != ROOM_STATUS_RENTED:
        raise ValueError("只有在租房源可以续签")
    try:
        span = int(months)
    except (TypeError, ValueError):
        raise ValueError("续签月数无效") from None
    if span < 1:
        raise ValueError("续签月数必须大于 0")
    old_end = str(room.get("end_date") or "").strip()
    if old_end:
        try:
            base = dt.date.fromisoformat(old_end)
        except ValueError:
            raise ValueError("合同到期日格式不对，请先在房源里改好再续签") from None
    else:
        base = dt.date.today()
    new_end = add_months(base, span).isoformat()
    update_room(int(room["id"]), end_date=new_end)
    updated = get_room(int(room["id"]))
    if updated is None:
        raise ValueError("续签后读不到房源")
    return {
        "room_id": int(room["id"]),
        "old_end_date": old_end,
        "end_date": new_end,
        "months": span,
        "monthly_rent": updated.get("monthly_rent"),
        "deposit": updated.get("deposit"),
    }
