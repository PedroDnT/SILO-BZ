"""Parse a bond page's 6-month price chart into gap rows (#1386).

Input is a ``ChartCapture`` from ``src.fetchers.anbima_chart_fetcher``: the
JSON the price page loaded for its chart. Each point is one session with the
indicative PU as the chart draws it, rounded to 1 decimal, and no rate. Only
the sessions of the window (the gap of the 5-session tables) are kept:

* a session with no PU stays absent, never zero;
* nothing is computed: no rate, no interpolation, no full-precision PU;
* the chart must cover the whole window, or all of the bond's history inside
  it, or the parse fails, so a partial gap is never stored as if it were
  complete (the 6-month chart slides forward).

A chart whose shape is not the one this parser knows (no ``pus``, another
period, a date or PU that does not parse, a PU with more than 1 decimal, a
duplicate session) raises ``AnbimaParseError``.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from typing import Any

from src.parsers.anbima_debenture import AnbimaParseError
from src.parsers.validation import DataValidator

_VALIDATOR = DataValidator()
CHART_PERIOD = 6
WHOLE_HISTORY = 0
# The chart prints the PU with at most 1 decimal. A PU with more would make the
# stored precision note untrue, so it fails the parse instead.
_PU = re.compile(r"^\d+(\.\d)?$")
PRECISION_NOTE = ("Indicative PU as the bond page's 6-month price chart draws it: rounded to 1 decimal. "
                  "No rate, bid, ask, duration or NTN-B reference is published there.")


def _date(value: Any, codigo: str, what: str) -> date:
    ok, msg = _VALIDATOR.validate_field(what, value, "date")
    if not ok:
        raise AnbimaParseError(f"{codigo}: chart {what} {value!r}: {msg}")
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise AnbimaParseError(f"{codigo}: chart {what} {value!r} is not yyyy-mm-dd") from exc


def _pu(value: Any, codigo: str, session: date) -> Decimal:
    text = str(value).strip()
    ok, msg = _VALIDATOR.validate_field("valor_pu_indicativo", text, "numeric")
    if not ok or not _PU.match(text):
        raise AnbimaParseError(f"{codigo}: chart PU {value!r} on {session}: {msg or 'not a 1-decimal PU'}")
    pu = Decimal(text)
    if pu <= 0:
        raise AnbimaParseError(f"{codigo}: chart PU {value!r} on {session} is not positive")
    return pu


def parse_chart(capture, start: date, end: date) -> list[dict[str, Any]]:
    """Rows ``{codigo, data_referencia, pu_indicativo_rounded_brl}`` for the
    sessions from ``start`` to ``end`` (both included) that have a PU."""
    if start > end:
        raise ValueError(f"window start {start} is after its end {end}")
    codigo = capture.codigo
    try:
        data = json.loads(capture.body)
    except ValueError as exc:
        raise AnbimaParseError(f"{codigo}: chart body is not JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("pus"), list):
        raise AnbimaParseError(f"{codigo}: chart has no 'pus' list")
    # The page asks for 6 months; a bond younger than that gets its whole
    # history instead, labelled period 0 ("Total").
    if data.get("periodo") not in (CHART_PERIOD, WHOLE_HISTORY):
        raise AnbimaParseError(f"{codigo}: chart period {data.get('periodo')!r}, expected {CHART_PERIOD}")
    shown = data.get("datas_filtradas")
    if not isinstance(shown, dict):
        raise AnbimaParseError(f"{codigo}: chart has no 'datas_filtradas'")
    first = _date(shown.get("data_inicio"), codigo, "data_inicio")
    last = _date(shown.get("data_fim"), codigo, "data_fim")
    # The chart clamps its range to the bond's own history: a bond first priced
    # inside the window starts there, and nothing older exists to miss. Any
    # other short range means the 6-month chart has slid past the window.
    held = data.get("datas_disponiveis")
    if not isinstance(held, dict):
        raise AnbimaParseError(f"{codigo}: chart has no 'datas_disponiveis'")
    held_first = _date(held.get("data_inicio"), codigo, "first available date")
    held_last = _date(held.get("data_fim"), codigo, "last available date")
    if (first > start and first != held_first) or (last < end and last != held_last):
        raise AnbimaParseError(f"{codigo}: chart covers {first} to {last}, not the whole window {start} to {end}")

    rows, seen = [], set()
    for point in data["pus"]:
        if not isinstance(point, dict):
            raise AnbimaParseError(f"{codigo}: chart point is not an object: {point!r}")
        session = _date(point.get("data"), codigo, "data")
        if "valor_pu_indicativo" not in point:
            # A published null is a session without PU; a missing field is a
            # changed layout, never read as "no price".
            raise AnbimaParseError(f"{codigo}: chart point {session} has no 'valor_pu_indicativo' field")
        if session in seen:
            raise AnbimaParseError(f"{codigo}: chart repeats session {session}")
        seen.add(session)
        if not start <= session <= end:
            continue
        value = point.get("valor_pu_indicativo")
        if value is None or str(value).strip() in ("", "-", "--"):
            continue  # no PU that session: absent, never zero
        rows.append({"codigo": codigo, "data_referencia": session,
                     "pu_indicativo_rounded_brl": _pu(value, codigo, session)})
    return rows
