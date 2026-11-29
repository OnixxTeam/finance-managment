import math
import re
from dataclasses import dataclass
from datetime import date

TYPE_EXPENSE = "Расход"
TYPE_INCOME = "Доход"

AMOUNT_RE = re.compile(r"(-?\d+(?:[.,]\d+)?)\s*(тысяч[аи]?|тыс\.?|к|k)?", re.IGNORECASE)

AMOUNT_MULTIPLIERS = {
    "к": 1000,
    "k": 1000,
    "тыс": 1000,
    "тыс.": 1000,
    "тысяча": 1000,
    "тысячи": 1000,
}


@dataclass(frozen=True)
class Entry:
    day: date
    description: str
    amount: float
    category: str
    entry_type: str


def parse_entry(text: str) -> tuple[str, float] | None:
    match = AMOUNT_RE.search(text)
    if not match:
        return None
    amount = float(match[1].replace(",", "."))
    suffix = (match[2] or "").lower().rstrip(".")
    amount *= AMOUNT_MULTIPLIERS.get(suffix, 1)
    description = (text[: match.start()] + text[match.end() :]).strip()
    if not description or not math.isfinite(amount):
        return None
    return description, amount
