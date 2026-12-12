"""金额：Decimal 量化、水电费、汇总。"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Sequence

# 金额量化到「分」；全程序统一 ROUND_HALF_UP（四舍五入，不是银行家舍入）。
MONEY_CENT = Decimal("0.01")
MONEY_ROUNDING = ROUND_HALF_UP


def to_decimal(value: Any, field: str = "amount") -> Decimal:
    """把任意输入转为 ``Decimal``（不做舍入）。

    浮点走 ``Decimal(str(value))``，避免 ``Decimal(0.1)`` 引入二进制误差；
    数据库 REAL 读出的已有金额也按此路径无损进入十进制计算层。
    """
    if isinstance(value, bool):
        raise ValueError(f"{field} 必须是数字，收到：{value!r}")
    try:
        if isinstance(value, Decimal):
            number = value
        elif isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"{field} 必须是有限数字")
            number = Decimal(str(value))
        else:
            text = str(value).strip()
            if not text:
                raise ValueError(f"{field} 必须是数字，收到：{value!r}")
            number = Decimal(text)
    except (InvalidOperation, ValueError, TypeError, OverflowError) as exc:
        if isinstance(exc, ValueError) and field in str(exc):
            raise
        raise ValueError(f"{field} 必须是数字，收到：{value!r}") from None
    if not number.is_finite():
        raise ValueError(f"{field} 必须是有限数字")
    return number


def quantize_money(value: Any, field: str = "amount") -> Decimal:
    """四舍五入到分（``ROUND_HALF_UP``），返回 ``Decimal``。"""
    number = to_decimal(value, field)
    try:
        return number.quantize(MONEY_CENT, rounding=MONEY_ROUNDING)
    except (InvalidOperation, OverflowError):
        raise ValueError(f"{field} 超出可计算范围") from None


def money_float(value: Any, field: str = "amount") -> float:
    """量化到分后返回 float，供写入 REAL / 对外 API 使用。"""
    return float(quantize_money(value, field))


def sum_money(
    values: Sequence[Any] | None = None,
    *extra: Any,
    field: str = "amount",
) -> float:
    """多笔金额按分累加，避免 float 漂移；结果再四舍五入到分。"""
    total = Decimal("0")
    items: list[Any] = []
    if values is not None:
        items.extend(values)
    items.extend(extra)
    for item in items:
        if item is None or (isinstance(item, str) and not item.strip()):
            continue
        total += quantize_money(item, field)
    return float(total.quantize(MONEY_CENT, rounding=MONEY_ROUNDING))


def calc_utility_fee(
    usage: Any,
    price: Any,
    *,
    usage_field: str = "usage",
    price_field: str = "price",
) -> float:
    """水电费：单价 × 用量，乘积再 ``ROUND_HALF_UP`` 到分。

    用量先量化到分位精度（与抄表读数一致）；单价保持输入精度参与乘法，
    避免把 0.005 这类极小单价提前进成 0.01 造成多收。入库的单价本身
    仍由 ``_norm_money`` 四舍五入到分。
    """
    usage_dec = quantize_money(usage, usage_field)
    price_dec = to_decimal(price, price_field)
    try:
        fee = (usage_dec * price_dec).quantize(
            MONEY_CENT, rounding=MONEY_ROUNDING
        )
    except (InvalidOperation, OverflowError):
        raise ValueError("水电费用超出可计算范围") from None
    return float(fee)


def format_money(value: Any, *, empty: str = "—") -> str:
    """统一金额显示：¥1,234.56；非法值返回 empty。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return empty
    try:
        amount = quantize_money(value)
    except (ValueError, InvalidOperation, OverflowError):
        return empty
    return f"¥{amount:,.2f}"


def _norm_money(value: Any, field: str) -> float:
    """校验非负金额/读数，并四舍五入到分后返回 float。"""
    number = quantize_money(value, field)
    if number < 0:
        raise ValueError(f"{field} 不能为负数")
    return float(number)


def _norm_optional_money(value: Any, field: str) -> float | None:
    """允许 None 的读数/金额；空字符串也按未填写处理。"""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _norm_money(value, field)



def _bill_total(
    rent_amount: float,
    water_fee: float,
    electric_fee: float,
    other_fee: float,
    hot_water_fee: float = 0.0,
) -> float:
    """房租 + 水/电/热水 + 其他，按分累加后再 ROUND_HALF_UP。"""
    return sum_money(
        (
            rent_amount,
            water_fee,
            electric_fee,
            hot_water_fee,
            other_fee,
        ),
        field="total_amount",
    )


