"""Money is an integer number of paise everywhere. Floats never touch an amount."""

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CLEAN = re.compile(r"(?:INR|Rs\.?|₹|,|\s)", re.IGNORECASE)


def to_paise(value: str | int | Decimal) -> int:
    """Parse a rupee amount ("₹1,18,000.00") into paise. Raises ValueError if it is not one."""
    if isinstance(value, float):
        raise TypeError("floats are not accepted as money")
    try:
        amount = Decimal(_CLEAN.sub("", str(value)))
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {value!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"not an amount: {value!r}")
    return round_paise(amount * 100)


def round_paise(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def percent_of(paise: int, percent: Decimal) -> int:
    return round_paise(Decimal(paise) * percent / 100)


def format_inr(paise: int) -> str:
    """Format with Indian digit grouping: 11800000 -> '₹1,18,000.00'."""
    sign = "-" if paise < 0 else ""
    rupees, rest = divmod(abs(paise), 100)
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join([*groups, tail])}.{rest:02d}"
