"""金额/日期/文案格式化与交租日顺延辅助。"""

from __future__ import annotations

import calendar
import datetime as dt
import math
from typing import Any

import database as db

from rentmgr.ui.theme import WEEKDAYS

def money_text(value: Any) -> str:
    """金额显示统一走 database.format_money（Decimal + ROUND_HALF_UP）。"""
    return db.format_money(value)


def date_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def name_text(value: Any) -> str:
    text = str(value or "").strip()
    return text or "—"


def days_text(value: Any, overdue_label: str | None = None) -> str:
    try:
        days = int(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if days < 0:
        if overdue_label:
            return f"{overdue_label} {abs(days)} 天"
        return f"{days} 天"
    return "今天" if days == 0 else f"{days} 天"


def number_to_text(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(number):
        return ""
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def chinese_today() -> str:
    today = dt.date.today()
    return (
        f"{today.year}年{today.month}月{today.day}日 "
        f"{WEEKDAYS[today.weekday()]}"
    )


def qty_text(value: Any) -> str:
    """把水电读数/用量格式化为简短数字，缺省显示为破折号。"""
    if value is None or str(value).strip() == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(number):
        return "—"
    text = f"{number:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def chinese_month_text(value: Any) -> str:
    try:
        parsed = dt.datetime.strptime(str(value or "").strip(), "%Y-%m")
    except (ValueError, OverflowError):
        return str(value or "—")
    return f"{parsed.year}年{parsed.month}月"


def add_one_month(value: dt.date) -> dt.date:
    """返回下个月的同一天；月末自动取目标月份最后一天。

    例如 2026-01-31 -> 2026-02-28，2024-01-31 -> 2024-02-29。
    """
    return add_months(value, 1)


def add_months(value: dt.date, months: int) -> dt.date:
    """按原日期的日号顺延 months 个月；目标月没有这一天就取月末。

    日号始终取最初那天，不把中途被缩短的日期继续往后传。
    例如 2026-01-31 加 1 个月是 2026-02-28，加 3 个月是 2026-04-30。
    加 1 个月时与原来的下月同一天规则相同。
    """
    if not isinstance(value, dt.date):
        raise ValueError("日期无效，无法顺延。")
    try:
        steps = int(months)
    except (TypeError, ValueError):
        raise ValueError("顺延月数无效。") from None
    if steps < 1:
        raise ValueError("顺延月数必须大于 0。")
    try:
        month_index = value.year * 12 + (value.month - 1) + steps
        year, month_zero_based = divmod(month_index, 12)
        month = month_zero_based + 1
        day = min(value.day, calendar.monthrange(year, month)[1])
        return dt.date(year, month, day)
    except (ValueError, OverflowError):
        raise ValueError("日期超出可处理范围，无法顺延。") from None


def should_offer_next_pay_advance(
    bill_due_date: str | None, room_next_pay_date: str | None
) -> bool:
    """标记已收后是否应询问顺延下次交租日。

    仅当本账单应交日就是当前下次交租日（或房源尚未设置下次交租日）时返回 True。
    补收更早旧账时返回 False，避免从已超前的 next_pay_date 再 +1 月而漏掉一期。
    """
    due = str(bill_due_date or "").strip()
    existing_next = str(room_next_pay_date or "").strip()
    if not existing_next:
        return True
    if not due:
        return False
    return due == existing_next


def default_rent_end_date(start: dt.date) -> dt.date:
    """返回从 start 起满 1 个对日结算月的最后一天。

    统一按对日满月：目标月存在 start.day 时取该日前一天；
    只有目标月没有这个日号（如 31 日遇到 2 月）时才取月末。
    例如 2026-04-30 -> 2026-05-29，2026-02-28 -> 2026-03-27，
    2026-01-31 -> 2026-02-28。
    """
    if not isinstance(start, dt.date):
        return dt.date.today()
    try:
        target = add_one_month(start)
        last_day = calendar.monthrange(target.year, target.month)[1]
        if start.day > last_day:
            return dt.date(target.year, target.month, last_day)
        return target - dt.timedelta(days=1)
    except (ValueError, OverflowError):
        return start


class ReadingValidationError(ValueError):
    """本次读数小于上次读数时使用，便于界面区分错误标题。"""
