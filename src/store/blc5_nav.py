"""August pilot evidence shared by the independent preview and the transaction."""

import json
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from hashlib import sha256

from src import cnpj

AUGUST_BANK_SHA256 = "b03b2a8dd7eb02613570077c8509e156b1fc0c3970914c53ab138b6f933e7aa2"
AUGUST_DAILY_SHA256 = "f5e1e3e8e005b125cd343e18b8dc1e4b4e4535e8caf7359fb14d509c971e6f52"
# Reproduce from the two pinned ZIPs with python -m scripts.blc5_nav_preview.
AUGUST_NAV_SHA256 = "35277d9586194574fc822926fadfabf28c8e22cff36c72079e8c91b5fd0648e4"
AUGUST_SUBCLASS_SHA256 = "abdeccb12d7882d99bb2fad1d3de4bc7c1be0fd6f6978cdfafd174d31c25c4c3"


def _amount(value: Decimal) -> str:
    """Strip scale differences between CSV and NUMERIC, without rounding."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("expected a finite decimal amount")
    if value.is_zero():
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _digest(dataset: str, lines: dict) -> str:
    if not lines:
        raise ValueError("empty August evidence")
    header = f"fi/{dataset}/2026-08\n{AUGUST_BANK_SHA256}\n{AUGUST_DAILY_SHA256}\n"
    digest = sha256(header.encode("ascii"))
    for key in sorted(lines):
        digest.update(lines[key].encode("ascii"))
    return digest.hexdigest()


def nav_digest(rows: Iterable[tuple[str, int, Decimal, Decimal | None]]) -> str:
    """Bind each holder, lot count, gross BRL and FI NAV to both revisions.

    The last field is literally 'null' for an unavailable NAV. Blank and zero
    cannot stand in for it. The restricted alphabet makes separators unambiguous.
    """
    lines = {}
    for holder, lots, gross, nav in rows:
        if (not isinstance(holder, str) or cnpj.exact(holder) != holder or holder in lines
                or type(lots) is not int or lots <= 0):
            raise ValueError("invalid or duplicate August holder or invalid lot count")
        denominator = "null" if nav is None else _amount(nav)
        lines[holder] = f"{holder},{lots},{_amount(gross)},{denominator}\n"
    return _digest("cda_bancos", lines)


def subclass_digest(rows: Iterable[tuple[str, str, date, Decimal]]) -> str:
    """Bind last non-null subclass observations, including exact reporting dates."""
    lines = {}
    for holder, subclass, day, nav in rows:
        if (not isinstance(holder, str) or cnpj.exact(holder) != holder
                or not isinstance(subclass, str) or (holder, subclass) in lines
                or type(day) is not date or (day.year, day.month) != (2026, 8)):
            raise ValueError("invalid or duplicate August subclass observation")
        # Subclass names can be blank and are arbitrary text, so quote them.
        fields = [holder, subclass, day.isoformat(), _amount(nav)]
        lines[holder, subclass] = json.dumps(fields, separators=(",", ":")) + "\n"
    return _digest("inf_diario", lines)
