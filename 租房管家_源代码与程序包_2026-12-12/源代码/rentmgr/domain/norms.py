"""日期/月份/状态/ID 等规范化与「今天」。"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from rentmgr.domain.constants import BILL_STATUSES, ROOM_STATUSES

_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")
_LOOSE_DATE_PATTERN = re.compile(
    r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$"
)
_LOOSE_MONTH_PATTERN = re.compile(r"^(\d{4})[-/.年](\d{1,2})月?$")


def _clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()

def parse_user_date(value: Any) -> dt.date:
    """把用户输入收成日期。允许 2026-1-2、2026/1/2、2026.1.2、2026年1月2日。"""
    text = _clean_text(value)
    if not text:
        raise ValueError("日期不能为空")
    if _ISO_DATE_PATTERN.fullmatch(text):
        return dt.date.fromisoformat(text)
    matched = _LOOSE_DATE_PATTERN.fullmatch(text)
    if not matched:
        raise ValueError(f"日期看不懂：{text}")
    year, month, day = (int(matched.group(1)), int(matched.group(2)), int(matched.group(3)))
    return dt.date(year, month, day)


def parse_user_month(value: Any) -> str:
    """把用户输入收成 YYYY-MM。允许 2026-1、2026/1、2026.1、2026年1月。"""
    text = _clean_text(value)
    if not text:
        raise ValueError("月份不能为空")
    if _ISO_MONTH_PATTERN.fullmatch(text):
        parsed = dt.datetime.strptime(text, "%Y-%m")
        return parsed.strftime("%Y-%m")
    matched = _LOOSE_MONTH_PATTERN.fullmatch(text)
    if not matched:
        raise ValueError(f"月份看不懂：{text}")
    year, month = int(matched.group(1)), int(matched.group(2))
    return dt.date(year, month, 1).strftime("%Y-%m")


def _norm_date(value: Any, field: str, required: bool = False) -> str:
    """校验并规范化为 YYYY-MM-DD；空值仅在非必填时允许。

    界面可以写 2026/1/2，入库仍统一成 YYYY-MM-DD，避免比较和出账周期算错。
    """
    text = _clean_text(value)
    if not text:
        if required:
            raise ValueError(f"{field} 不能为空，格式为 YYYY-MM-DD")
        return ""
    try:
        return parse_user_date(text).isoformat()
    except (ValueError, OverflowError):
        raise ValueError(
            f"{field} 格式必须是有效日期，例如 2026-01-02，收到：{text!r}"
        ) from None


def _norm_month(value: Any, field: str = "bill_month") -> str:
    text = _clean_text(value)
    if not text:
        raise ValueError(f"{field} 不能为空，格式为 YYYY-MM")
    try:
        return parse_user_month(text)
    except (ValueError, OverflowError):
        raise ValueError(f"{field} 格式必须是 YYYY-MM，收到：{text!r}") from None


def _norm_room_status(value: Any) -> str:
    text = _clean_text(value)
    if text not in ROOM_STATUSES:
        raise ValueError(f"房源状态必须是 {'/'.join(ROOM_STATUSES)}，收到：{text!r}")
    return text


def _norm_bill_status(value: Any) -> str:
    text = _clean_text(value)
    if text not in BILL_STATUSES:
        raise ValueError(f"账单状态必须是 {'/'.join(BILL_STATUSES)}，收到：{text!r}")
    return text


def _norm_id(value: Any, field: str = "id") -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 必须是整数，收到：{value!r}") from None
    return number


def _norm_days(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是非负整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} 必须是非负整数，收到：{value!r}") from None
    if number < 0:
        raise ValueError(f"{field} 不能为负数")
    return number


def _norm_limit(value: Any) -> int | None:
    if value is None:
        return None
    limit = _norm_id(value, "limit")
    if limit <= 0:
        raise ValueError("limit 必须是正整数")
    return limit


def _today_iso() -> str:
    return dt.date.today().isoformat()


def _coerce_today(value: Any = None) -> dt.date:
    """把 None / date / datetime / ISO 字符串统一成 date。"""
    if value is None:
        return dt.date.today()
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(_clean_text(value))
    except ValueError:
        raise ValueError(f"today 格式必须是 YYYY-MM-DD，收到：{value!r}") from None

