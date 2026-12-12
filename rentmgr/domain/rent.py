"""租金周期：对齐交租日、含首尾对日满月法。"""

from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from rentmgr.domain.money import MONEY_CENT, MONEY_ROUNDING, quantize_money, _norm_money
from rentmgr.domain.norms import _norm_date, _norm_days, _norm_month


def align_pay_day_to_month(bill_month: str, pay_day: int) -> str:
    """把交租日号对齐到指定账单月份，返回 YYYY-MM-DD。

    例如 pay_day=31、bill_month=2026-02 -> 2026-02-28。
    """
    month_text = _norm_month(bill_month)
    if isinstance(pay_day, bool):
        raise ValueError("pay_day 必须是 1-31 的整数")
    try:
        day = int(pay_day)
    except (TypeError, ValueError):
        raise ValueError(f"pay_day 必须是 1-31 的整数，收到：{pay_day!r}") from None
    if day < 1 or day > 31:
        raise ValueError(f"pay_day 必须是 1-31 的整数，收到：{pay_day!r}")
    year, month = map(int, month_text.split("-"))
    last_day = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(day, last_day)).isoformat()


def next_rent_period_for_room(
    bill_month: str,
    pay_day: int,
    months: int = 1,
    prev_rent_end: str = "",
) -> tuple[str, str]:
    """计算房间在指定账单月份的下一期结算周期。

    若提供了上一期账单的结束日 ``prev_rent_end``，则本期起点不早于
    ``prev_rent_end + 1 天``，避免 29/30/31 号交租跨短月后闭区间重叠或漏收。
    """
    aligned = align_pay_day_to_month(bill_month, pay_day)
    start_text = aligned
    prev_end_clean = str(prev_rent_end or "").strip()
    if prev_end_clean:
        prev_end_date = dt.date.fromisoformat(_norm_date(prev_end_clean, "prev_rent_end", required=True))
        next_after_prev = (prev_end_date + dt.timedelta(days=1)).isoformat()
        if next_after_prev > start_text:
            start_text = next_after_prev
    start = dt.date.fromisoformat(start_text)
    try:
        span = int(months)
    except (TypeError, ValueError):
        span = 1
    if span < 1:
        span = 1
    end = _period_full_month_end(start, span)
    return start_text, end.isoformat()


def default_rent_period_for_pay_day(
    bill_month: str, pay_day: int, months: int = 1
) -> tuple[str, str]:
    """按账单月份与交租日号生成默认结算周期（满 months 个对日月）。"""
    start_text = align_pay_day_to_month(bill_month, pay_day)
    start = dt.date.fromisoformat(start_text)
    try:
        span = int(months)
    except (TypeError, ValueError):
        span = 1
    if span < 1:
        span = 1
    end = _period_full_month_end(start, span)
    return start_text, end.isoformat()


def _period_full_month_end(
    start: dt.date, months: int
) -> dt.date:
    """返回从 start 起满 months 个对日结算月的最后一天。

    统一按对日满月：目标月存在 start.day 时取该日前一天；
    只有目标月没有这个日号（如 31 日遇到 2 月）时才取目标月最后一天。
    例如：
    * 2026-04-30 满 1 个月到 2026-05-29；
    * 2026-02-28 满 1 个月到 2026-03-27；
    * 2026-01-31 满 1 个月到 2026-02-28（2 月没有 31 日）。
    """
    month_index = start.year * 12 + (start.month - 1) + months
    year, month_zero_based = divmod(month_index, 12)
    month = month_zero_based + 1
    if year < 1 or year > 9999:
        raise OverflowError("租金结算日期超出可处理范围")
    last_day = calendar.monthrange(year, month)[1]
    if start.day > last_day:
        return dt.date(year, month, last_day)
    return dt.date(year, month, start.day) - dt.timedelta(days=1)


def calculate_period_rent(
    monthly_rent: float,
    start_date: str,
    end_date: str,
    days_per_month: int = 30,
) -> dict[str, Any]:
    """按“含首尾对日满月法”计算一段租金结算周期的房租。

    规则：
    * 从 start_date 起，推进 1 个自然月的前一天算满 1 个月；
      目标月份不存在 start_date 的日号时，取目标月最后一天
      （如 01-31 至 02-28 / 闰年 02-29 算满 1 个月）。
    * 先按满月数 × 月租金计算，再用剩余零头天数按
      月租金 / days_per_month × 天数 折算；总天数含首尾。
    * 最终金额按 ROUND_HALF_UP 四舍五入到分（与全程序金额规则一致）。

    返回 rent_amount / full_months / extra_days / total_days / calc_note。
    """
    start_text = _norm_date(start_date, "start_date", required=True)
    end_text = _norm_date(end_date, "end_date", required=True)
    start = dt.date.fromisoformat(start_text)
    end = dt.date.fromisoformat(end_text)
    if end < start:
        raise ValueError(
            f"end_date 不能早于 start_date：{end_text} < {start_text}"
        )

    monthly_rent = _norm_money(monthly_rent, "monthly_rent")
    days_per_month = _norm_days(days_per_month, "days_per_month")
    if days_per_month <= 0:
        raise ValueError("days_per_month 必须是正整数")

    total_days = (end - start).days + 1

    full_months = 0
    last_full_end = start - dt.timedelta(days=1)
    months = 1
    # 日期上限约为公元 9999 年，120000 个月已足够覆盖全部合法区间。
    while months <= 120000:
        try:
            candidate = _period_full_month_end(start, months)
        except (OverflowError, ValueError):
            break
        if candidate > end:
            break
        full_months = months
        last_full_end = candidate
        months += 1

    extra_days = (end - last_full_end).days
    if extra_days < 0:  # 防御性兜底，正常路径不会发生
        extra_days = 0

    monthly_decimal = quantize_money(monthly_rent, "monthly_rent")
    daily_decimal = monthly_decimal / Decimal(days_per_month)
    raw_amount = (
        monthly_decimal * Decimal(full_months)
        + daily_decimal * Decimal(extra_days)
    )
    try:
        rounded = raw_amount.quantize(
            MONEY_CENT, rounding=MONEY_ROUNDING
        )
    except (InvalidOperation, OverflowError):
        raise ValueError("月租金超出可计算范围") from None
    rent_amount = float(rounded)

    range_text = f"{start_text} 至 {end_text}"
    if full_months == 0:
        calc_note = (
            f"{range_text}（{total_days}天，"
            f"按{days_per_month}天/月折算）"
        )
    elif extra_days == 0:
        calc_note = f"{range_text}（满{full_months}个月）"
    else:
        calc_note = (
            f"{range_text}（满{full_months}个月+{extra_days}天）"
        )

    return {
        "rent_amount": rent_amount,
        "full_months": full_months,
        "extra_days": extra_days,
        "total_days": total_days,
        "calc_note": calc_note,
    }


def add_months(
    value: dt.date, months: int, *, anchor_day: int | None = None
) -> dt.date:
    """按原日期（或锚定日号）顺延 months 个月；目标月没有这一天就取月末。

    传入 ``anchor_day`` 时始终以该日号对齐目标月，防止 31→28→28 永久漂移。
    例如 2026-01-31 加 1 个月是 2026-02-28，再以 anchor_day=31 加 1 个月回到 2026-03-31。
    """
    if not isinstance(value, dt.date):
        raise ValueError("日期无效，无法顺延。")
    try:
        steps = int(months)
    except (TypeError, ValueError):
        raise ValueError("顺延月数无效。") from None
    if steps < 1:
        raise ValueError("顺延月数必须大于 0。")
    target_day = value.day
    if anchor_day is not None:
        if isinstance(anchor_day, bool) or not (1 <= int(anchor_day) <= 31):
            raise ValueError("anchor_day 必须是 1-31 的整数。")
        target_day = int(anchor_day)
    try:
        month_index = value.year * 12 + (value.month - 1) + steps
        year, month_zero_based = divmod(month_index, 12)
        month = month_zero_based + 1
        day = min(target_day, calendar.monthrange(year, month)[1])
        return dt.date(year, month, day)
    except (ValueError, OverflowError):
        raise ValueError("日期超出可处理范围，无法顺延。") from None

