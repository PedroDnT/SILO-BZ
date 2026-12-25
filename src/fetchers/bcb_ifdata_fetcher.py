"""BCB IF.data fetcher: quarterly bank data from the Olinda OData service ``IFDATA``.

Two function imports, no API key:

* ``IfDataCadastro(AnoMes)`` -- the institution register for one quarter.
* ``IfDataValores(AnoMes, TipoInstituicao, Relatorio)`` -- every value of one
  report for one institution type, long (one row per institution and column).

Verified against the live service on 2026-12-17 (UTC-3):

* Parameters are passed as OData aliases, ``?@AnoMes=202406&@Relatorio='1'``,
  percent-encoded (``%40AnoMes``, ``%271%27``); that encoded form answers.
* ``$count`` is refused (HTTP 500 inline, 403 as a path segment), so there is
  no cheap "how many rows" probe.
* A quarter that is not published yet answers HTTP 200 with ``value: []``. The
  register can appear before the values, and the reports of one quarter
  appear one by one, so publication is per (type, report), not per quarter.
* One report for one type is at most ~106k rows (type 2, report 12, 2024Q2).
  A whole quarter is ~722k rows over 64 calls, about two minutes.
* Under a run of back-to-back calls Olinda sometimes answers a BCB-branded
  HTML page with HTTP 200, or HTTP 403, and the same URL answers JSON a moment
  later. This module turns the shared Olinda retry off for the page (a 403
  is permanent there), so it
  retries those two answers itself (``BCB_IFDATA_MAX_RETRIES``, default 3,
  ``BCB_IFDATA_RETRY_DELAY`` seconds, default 15, linear) and paces calls
  (``BCB_IFDATA_PACE_SECONDS``, default 1). An answer that is still bad after
  the last try raises ``BacenFetchError`` (``BacenSourceUnavailable`` for a page).

Every request goes through ``bacen_fetcher._olinda_request``: the same retry on
429/5xx and network errors, the same Olinda error envelope parsing, and a
failed call raises ``BacenFetchError``; never an empty list for a failure.
Calls are unpaged (``paginate=False``): the function imports return the whole
slice in one response, and ``$skip`` pages without an ``$orderby`` are not
guaranteed stable.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import date
from typing import Any, Dict, List, Tuple
from urllib.parse import quote, urlencode

import httpx

from . import bacen_fetcher
from .bacen_fetcher import BacenFetchError
from .http import Retry, env_retry_config, linear, retry_async

logger = logging.getLogger(__name__)

SERVICE = "IFDATA"

#: TipoInstituicao: 1 prudential conglomerates and independent institutions,
#: 2 financial conglomerates and independent institutions, 3 individual
#: institutions, 4 institutions with FX operations. Each type publishes a
#: different subset of the reports; the rest answer empty.
TIPOS: Tuple[int, ...] = (1, 2, 3, 4)

#: NumeroRelatorio as ListaDeRelatorio() lists it (1 Resumo ... 16 Carteira de
#: credito ativa por carteiras de instrumentos financeiros).
RELATORIOS: Tuple[str, ...] = tuple(str(n) for n in range(1, 17))

#: First quarter the backfill loads (2014Q1).
FIRST_ANO_MES = "201403"

_ANO_MES = re.compile(r"^[0-9]{4}(03|06|09|12)$")

_CADASTRO = "IfDataCadastro(AnoMes=@AnoMes)"
_VALORES = (
    "IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,"
    "Relatorio=@Relatorio)"
)


def check_ano_mes(ano_mes: str) -> str:
    """Return ``ano_mes`` when it is a quarter-end YYYYMM, else raise ValueError."""
    if not isinstance(ano_mes, str) or not _ANO_MES.match(ano_mes):
        raise ValueError(f"ano_mes must be a quarter-end YYYYMM (03/06/09/12), got {ano_mes!r}")
    return ano_mes


def quarter_end(d: date) -> str:
    """The YYYYMM of the quarter that contains ``d``."""
    return f"{d.year:04d}{((d.month - 1) // 3 + 1) * 3:02d}"


def previous_quarter(ano_mes: str) -> str:
    check_ano_mes(ano_mes)
    year, month = int(ano_mes[:4]), int(ano_mes[4:])
    return f"{year - 1:04d}12" if month == 3 else f"{year:04d}{month - 3:02d}"


def quarters_between(start: str, end: str) -> List[str]:
    """Every quarter-end YYYYMM from ``start`` to ``end``, inclusive, oldest first."""
    check_ano_mes(start)
    check_ano_mes(end)
    out: List[str] = []
    cur = end
    while cur >= start:
        out.append(cur)
        cur = previous_quarter(cur)
    return list(reversed(out))


def recent_quarters(today: date, n: int = 2) -> List[str]:
    """The last ``n`` quarter-ends strictly before the quarter holding ``today``.

    The current quarter has not closed, so it can never have data. Oldest first.
    """
    cur = previous_quarter(quarter_end(today))
    out = [cur]
    for _ in range(n - 1):
        cur = previous_quarter(cur)
        out.append(cur)
    return list(reversed(out))


def _transient(exc: BacenFetchError) -> bool:
    """An HTML page instead of JSON, or HTTP 403: the answers seen to clear on a retry."""
    text = str(exc)
    return "response is not JSON" in text or "HTTP 403" in text


async def _olinda_get(
    service: str, resource: str, params: Dict[str, str], *, paginate: bool = False,
) -> List[Dict[str, Any]]:
    """One unpaged Olinda GET through the shared request (retry, error envelope).

    Unlike ``bacen_fetcher._olinda_get``, a JSON body without a ``value`` list
    raises: that is a malformed answer, and reading it as ``[]`` would record
    the slice as "not published".
    """
    if paginate:
        raise ValueError("IF.data calls are unpaged")
    query = dict(params)
    query["$format"] = "json"
    url = f"{bacen_fetcher._OLINDA}/{service}/versao/v1/odata/{resource}"
    full = f"{url}?{urlencode(query, quote_via=quote)}"
    attempts, delay = bacen_fetcher._olinda_retry_config()
    async with httpx.AsyncClient(timeout=300.0) as client:
        payload = await bacen_fetcher._olinda_request(
            client, url, full, attempts=attempts, delay=delay,
            retry_pages=False,  # _get below retries a page, with its longer wait
        )
    value = payload.get("value") if isinstance(payload, dict) else None
    if not isinstance(value, list):
        raise BacenFetchError(f"{url}: JSON answer has no 'value' list: {str(payload)[:200]}")
    # The ingest replaces each institution's rows with what the answer holds,
    # so a paged answer read as complete could delete stored balances. No
    # IF.data answer was paged when measured (2026-12-17, largest ~106k rows):
    # a page link is a contract change and fails the slice (owner, #1464).
    if "@odata.nextLink" in payload:
        raise BacenFetchError(
            f"{url}: the answer is paged (@odata.nextLink); refusing a partial slice"
        )
    return value


async def _get(resource: str, params: Dict[str, str]) -> List[Dict[str, Any]]:
    """One unpaged Olinda call, paced, with the IF.data retry on transient answers."""
    attempts, delay = env_retry_config("BCB_IFDATA", attempts="3", delay="15")
    pace = float(os.getenv("BCB_IFDATA_PACE_SECONDS", "1"))

    async def attempt(n: int) -> List[Dict[str, Any]]:
        if pace > 0:
            await asyncio.sleep(pace)
        try:
            return await _olinda_get(SERVICE, resource, params, paginate=False)
        except BacenFetchError as exc:
            if _transient(exc):
                logger.warning("IF.data %s %s attempt=%d/%d: %s", resource.split("(")[0], params, n, attempts, str(exc)[:200])
                raise Retry(exc) from exc
            raise

    return await retry_async(
        attempt,
        attempts=attempts,
        backoff=linear(delay),
        exhausted=lambda last, n: bacen_fetcher._exhausted_error(
            f"IF.data {resource.split('(')[0]} {params}: failed after {n} attempts: {last}", last
        ),
    )


async def fetch_cadastro(ano_mes: str) -> List[Dict[str, Any]]:
    """The institution register of one quarter, as published. Raises on failure."""
    check_ano_mes(ano_mes)
    return await _get(_CADASTRO, {"@AnoMes": ano_mes})


async def fetch_valores(ano_mes: str, tipo: int, relatorio: str) -> List[Dict[str, Any]]:
    """Every value of one report for one institution type and quarter. Raises on failure."""
    check_ano_mes(ano_mes)
    if tipo not in TIPOS:
        raise ValueError(f"TipoInstituicao must be one of {TIPOS}, got {tipo!r}")
    if relatorio not in RELATORIOS:
        raise ValueError(f"Relatorio must be one of {RELATORIOS}, got {relatorio!r}")
    return await _get(
        _VALORES,
        {
            "@AnoMes": ano_mes,
            "@TipoInstituicao": str(tipo),
            # Relatorio is an Edm.String parameter: a quoted literal.
            "@Relatorio": f"'{relatorio}'",
        },
    )


__all__ = [
    "BacenFetchError",
    "FIRST_ANO_MES",
    "RELATORIOS",
    "TIPOS",
    "check_ano_mes",
    "fetch_cadastro",
    "fetch_valores",
    "previous_quarter",
    "quarter_end",
    "quarters_between",
    "recent_quarters",
]
