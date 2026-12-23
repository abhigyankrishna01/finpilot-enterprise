"""Pure GST rules: GSTIN checksum, place of supply, date-effective rates.

The rate table is a small demo master keyed by HSN/SAC. In a deployment it would be
loaded from the customer's tax master, but the lookup semantics stay the same: the rate
is the one in force on the invoice date, not the one in force today.
"""

import re
from datetime import date
from decimal import Decimal

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_IRN = re.compile(r"^[0-9a-f]{64}$")

STATES = {
    "06": "Haryana", "07": "Delhi", "09": "Uttar Pradesh", "19": "West Bengal", "24": "Gujarat",
    "27": "Maharashtra", "29": "Karnataka", "32": "Kerala", "33": "Tamil Nadu", "36": "Telangana",
}  # fmt: skip

_GST_2_0 = date(2025, 9, 22)
_START = date(2017, 7, 1)

# HSN/SAC prefix -> [(effective from, rate %)], oldest first.
RATES: dict[str, list[tuple[date, Decimal]]] = {
    "2523": [(_START, Decimal(28)), (_GST_2_0, Decimal(18))],  # cement
    "8415": [(_START, Decimal(28)), (_GST_2_0, Decimal(18))],  # air conditioners
    "7308": [(_START, Decimal(18))],  # steel structures
    "7318": [(_START, Decimal(18))],  # screws, bolts, nuts
    "8471": [(_START, Decimal(18))],  # computers
    "8536": [(_START, Decimal(18))],  # electrical switching apparatus
    "9403": [(_START, Decimal(18))],  # furniture
    "9965": [(_START, Decimal(5))],  # goods transport by road
    "9983": [(_START, Decimal(18))],  # professional and technical services
    "9985": [(_START, Decimal(18))],  # support services
}


def gstin_check_digit(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = _ALPHABET.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return _ALPHABET[(36 - total % 36) % 36]


def is_valid_gstin(gstin: str) -> bool:
    return bool(_GSTIN.match(gstin)) and gstin_check_digit(gstin[:14]) == gstin[14]


def make_gstin(state: str, pan: str, entity: str = "1") -> str:
    body = f"{state}{pan}{entity}Z"
    return body + gstin_check_digit(body)


def is_valid_irn(irn: str) -> bool:
    return bool(_IRN.match(irn))


def is_interstate(supplier_gstin: str, place_of_supply: str) -> bool:
    return supplier_gstin[:2] != place_of_supply


def rate_for(hsn: str, on: date) -> Decimal | None:
    """Rate in force on a date, matching the longest known HSN prefix. None if unknown."""
    for length in range(len(hsn), 1, -1):
        history = RATES.get(hsn[:length])
        if history:
            current = [rate for start, rate in history if start <= on]
            return current[-1] if current else None
    return None


def financial_year(on: date) -> str:
    start = on.year if on.month >= 4 else on.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def normalise_number(number: str) -> str:
    """Canonical form of a document number: 'inv/0012-A' and 'INV-12A' compare equal."""
    text = re.sub(r"[^A-Z0-9]+", "-", number.upper()).strip("-")
    text = re.sub(r"(?<![0-9])0+(?=[0-9])", "", text)
    # Keep separators that sit between digits: 1-12 and 11-2 are different documents.
    return re.sub(r"(?<![0-9])-|-(?![0-9])", "", text)
