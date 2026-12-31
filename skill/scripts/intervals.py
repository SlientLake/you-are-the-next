"""Closed display intervals with exact rational endpoints; never round a bound."""

import re
from decimal import Decimal
from fractions import Fraction

NUMBER = re.compile(r"([+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(%|×|x)?")


def display(value):
    """A decimal string preserves trailing zeros. A count can be explicitly exact."""
    exact = isinstance(value, dict) and set(value) == {"exact"}
    if exact:
        value = value["exact"]
    if not isinstance(value, str):
        raise ValueError("数字须为保留末尾零的字符串")
    match = NUMBER.fullmatch(value.strip().replace("−", "-").replace("％", "%"))
    if not match:
        raise ValueError("数值格式不明确，请统一单位并保留原始精度")
    decimal = Decimal(match[1].replace(",", ""))
    exponent = decimal.as_tuple().exponent
    # Bound exponent expansion on untrusted model input, not grading thresholds.
    if abs(exponent) > 4096 or len(match[1]) > 4096:
        raise ValueError("数值过长，请人工核对")
    scale = Fraction(1, 100) if match[2] == "%" else Fraction(1)
    center = Fraction(decimal) * scale
    radius = 0 if exact else scale * Fraction(10) ** exponent / 2
    return center - radius, center + radius


def interval(operation, values):
    if not isinstance(values, list) or not values:
        raise ValueError("缺少原始分项")
    spans = [display(v) for v in values]
    if operation == "compare" and len(spans) == 1:
        return spans[0]
    if operation in ("mean", "sum"):
        divisor = len(spans) if operation == "mean" else 1
        return tuple(sum(bound) / divisor for bound in zip(*spans))
    if len(spans) != 2:
        raise ValueError("比值、乘积和差值需要两个输入")
    (a, b), (c, d) = spans
    if operation == "difference":
        return a - d, b - c
    if operation in ("ratio", "reduction", "growth"):
        if c <= 0 <= d:
            raise ValueError("分母区间含零，无法确定有限倍率范围")
        c, d = 1 / d, 1 / c
    elif operation != "product":
        raise ValueError("不支持的运算，请人工复核")
    endpoints = (a * c, a * d, b * c, b * d)
    low, high = min(endpoints), max(endpoints)
    if operation == "reduction":
        return 1 - high, 1 - low
    if operation == "growth":
        return low - 1, high - 1
    return low, high


def audit(calculation):
    if "formula" in calculation:
        raise ValueError("不要混用自定义表达式，请将计算口径转成一种支持的 operation")
    low, high = interval(calculation["operation"], calculation["values"])
    left, right = display(calculation["reported"])
    return {
        "possible": [str(low), str(high)],
        "reported": [str(left), str(right)],
        "overlap": low <= right and left <= high,
    }
