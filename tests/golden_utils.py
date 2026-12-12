"""金标准快照：把结果规范成稳定 JSON 文本，便于逐字节对比。

不修改业务源码；仅供 tests 使用。
"""

from __future__ import annotations

import json
import math
from decimal import Decimal
from typing import Any


def money_str(value: Any) -> str:
    """金额规范为两位小数字符串（与 ROUND_HALF_UP 到分的展示一致）。"""
    if value is None:
        return "null"
    if isinstance(value, Decimal):
        quantized = value.quantize(Decimal("0.01"))
        return format(quantized, "f")
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        raise ValueError(f"非法金额：{value!r}")
    return f"{number:.2f}"


def _normalize(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        # 浮点金额统一成两位小数字符串，避免跨平台 repr 差异。
        return money_str(value)
    if isinstance(value, Decimal):
        return money_str(value)
    if isinstance(value, dict):
        return {str(key): _normalize(value[key]) for key in sorted(value)}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    return str(value)


def canonical_json(payload: Any) -> str:
    """稳定序列化：排序键、无 ASCII 转义、末尾换行。"""
    normalized = _normalize(payload)
    return (
        json.dumps(
            normalized,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            separators=(",", ": "),
        )
        + "\n"
    )


def assert_golden_bytes(actual_text: str, expected_text: str, label: str) -> None:
    """逐字节对比；失败时给出首处差异位置。"""
    if actual_text == expected_text:
        return
    limit = min(len(actual_text), len(expected_text))
    index = 0
    while index < limit and actual_text[index] == expected_text[index]:
        index += 1
    actual_snippet = actual_text[max(0, index - 40) : index + 80]
    expected_snippet = expected_text[max(0, index - 40) : index + 80]
    raise AssertionError(
        f"金标准漂移：{label} @ byte {index}\n"
        f"--- actual ---\n{actual_snippet!r}\n"
        f"--- expected ---\n{expected_snippet!r}\n"
    )
