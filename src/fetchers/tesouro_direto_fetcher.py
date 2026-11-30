"""Tesouro Direto fetcher — the Treasury's daily posted rates and prices per title.

One public CSV on the Tesouro Transparente open-data portal (CKAN dataset
``taxas-dos-titulos-ofertados-pelo-tesouro-direto``, ODbL licence) holds the
whole history: every title the retail platform offered, every base date from
2004-12-31. The publisher refreshes it on the business day after each session
and states that past values "may be revised", so a stored copy is upserted,
never only appended.

Contract, verified on the live file 2026-11-16 (14.7 MB, 178,594 rows):

    Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;PU Compra Manha;PU Venda Manha;PU Base Manha
    Tesouro Selic;01/03/2031;13/11/2026;0,11;0,12;20211,26;20192,26;20192,26

  * ``;`` separator, ``,`` decimal, dates ``dd/mm/yyyy``. The metadata sheet
    says thousands are separated by ``.``; the live file has none. Both parse.
  * The key (Tipo Titulo, Data Vencimento, Data Base) is unique: 0 duplicates.
  * Rates are percent a year and can be negative (a Tesouro Selic spread, an
    IPCA+ real rate in 2020). They are stored as published.
  * ``PU Compra`` / ``PU Venda`` are ``0,00`` when the title is not on sale on
    that side (49 rows, mostly the day before maturity). That is the
    publisher's "not offered" marker, not a price: it becomes NULL.
  * What the numbers are: the Treasury's posted morning quote on its retail
    platform, not a trade. ``PU Base`` is the same-day mark the platform uses
    for holdings (metadata sheet).

Storage is src/pipeline/tesouro_pipeline.py. Nothing here fills or guesses: a
changed header raises, and a row whose date or number does not parse is dropped
and counted.
"""

from __future__ import annotations

import csv
import io
import logging
import os
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .http import Retry, env_retry_config, linear, retry_async

logger = logging.getLogger(__name__)

CSV_URL = (
    "https://www.tesourotransparente.gov.br/ckan/dataset/"
    "df56aa42-484a-4a59-8184-7676580c81e3/resource/"
    "796d2059-14e9-44e3-80c9-2d9e30b405c1/download/precotaxatesourodireto.csv"
)
# The relay runs in Supabase's São Paulo region (supabase/functions/tesouro-relay).
RELAY_REGION = "sa-east-1"

# CSV header → column in tesouro_direto_daily, in the file's order.
FIELD_MAP: Dict[str, str] = {
    "Tipo Titulo": "tipo_titulo",
    "Data Vencimento": "data_vencimento",
    "Data Base": "data_base",
    "Taxa Compra Manha": "taxa_compra",
    "Taxa Venda Manha": "taxa_venda",
    "PU Compra Manha": "pu_compra",
    "PU Venda Manha": "pu_venda",
    "PU Base Manha": "pu_base",
}
_DATES = ("data_vencimento", "data_base")
_RATES = ("taxa_compra", "taxa_venda")
_PRICES = ("pu_compra", "pu_venda", "pu_base")

_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class TesouroFetchError(RuntimeError):
    """The download failed or the file is not the documented CSV."""


class TesouroUnreachable(TesouroFetchError):
    """Every attempt failed to connect: the host refused or dropped the connection.

    Only this case may be tolerated for a few days by the pipeline (#1201):
    since 2026-11-22 the host refuses GitHub's runners on most mornings. An HTTP
    error status or a malformed file is not this class and always fails.
    """


def _retry_config() -> Tuple[int, float]:
    # 6 attempts, linear 30 s: the waits are 30+60+90+120+150 s, about 7.5 min.
    # The old budget (4 attempts, 5 s) gave up in about 30 s, and the host
    # refused the connection on 4 of 6 daily runs (2026-11-21..26, #1201).
    # The file holds the whole history, so a later try loses no data.
    return env_retry_config("TESOURO", attempts="6", delay="30")


def _describe(exc: BaseException) -> str:
    """``ConnectError()`` prints as an empty string; keep the class name."""
    text = str(exc)
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _relay_config() -> Tuple[str, str]:
    """``(url, token)`` of the São Paulo relay, or empty strings when it is not set."""
    return (
        (os.getenv("TESOURO_RELAY_URL") or "").strip(),
        (os.getenv("DJEN_RELAY_TOKEN") or "").strip(),
    )


async def fetch_csv() -> bytes:
    """GET the whole file. Persistent HTTP errors raise ``TesouroFetchError``.

    The direct fetch goes first. When every direct attempt fails to connect
    and ``TESOURO_RELAY_URL`` + ``DJEN_RELAY_TOKEN`` are set, the same file is
    fetched once more through the ``tesouro-relay`` Edge Function in São Paulo
    (#1201): since 2026-11-22 the host refuses GitHub's runners. The relay
    returns the host's bytes unchanged, so the caller parses and validates
    them the same way.
    """
    try:
        return await _fetch_direct()
    except TesouroUnreachable as direct_exc:
        relay_url, token = _relay_config()
        if not (relay_url and token):
            raise
        logger.warning("Tesouro Direto direct fetch unreachable (%s); trying the relay", direct_exc)
        try:
            return await _fetch_relay(relay_url, token)
        except TesouroUnreachable as relay_exc:
            raise TesouroUnreachable(f"{direct_exc}; relay: {relay_exc}") from relay_exc


async def _fetch_direct() -> bytes:
    attempts, delay = _retry_config()
    async with httpx.AsyncClient(timeout=180.0, follow_redirects=True) as client:

        async def attempt(n: int) -> bytes:
            try:
                resp = await client.get(CSV_URL)
            except httpx.HTTPError as exc:
                logger.warning(
                    "Tesouro Direto request error attempt=%d/%d: %s", n, attempts, _describe(exc)
                )
                raise Retry(exc) from exc
            if resp.status_code in _RETRY_STATUSES:
                logger.warning("Tesouro Direto HTTP %s attempt=%d/%d", resp.status_code, n, attempts)
                raise Retry(TesouroFetchError(f"Tesouro Direto: HTTP {resp.status_code}"))
            if resp.status_code != 200:
                raise TesouroFetchError(
                    f"Tesouro Direto: HTTP {resp.status_code}: {resp.text[:200]}"
                )
            return resp.content

        return await retry_async(
            attempt,
            attempts=attempts,
            backoff=linear(delay),
            exhausted=lambda last, n: (
                TesouroUnreachable if isinstance(last, httpx.TransportError) else TesouroFetchError
            )(f"Tesouro Direto: failed after {n} attempts: {_describe(last)}"),
        )


# The relay sets this header on its own 502 only (it could not connect to the
# host). An upstream 502 passes through without it and is the host answering.
RELAY_UNREACHABLE_HEADER = "x-relay-unreachable"


class _RelayUnreachable(Exception):
    """The relay could not connect to the host either."""


async def _fetch_relay(relay_url: str, token: str) -> bytes:
    """GET the file through ``tesouro-relay``. The token goes to the relay only.

    The relay's own 502 (header ``x-relay-unreachable``) means the host refused
    São Paulo too, and a transport error means the relay itself was not
    reached: both stay ``TesouroUnreachable``,
    so the daily tolerance still applies. Any other non-200 (a 401 for a wrong
    token, the host's own 404 or 502) is ``TesouroFetchError`` and fails.
    """
    attempts, delay = env_retry_config("TESOURO_RELAY", attempts="3", delay="30")
    headers = {"x-relay-token": token, "x-region": RELAY_REGION}
    async with httpx.AsyncClient(timeout=180.0) as client:

        async def attempt(n: int) -> bytes:
            try:
                resp = await client.get(relay_url, headers=headers)
            except httpx.HTTPError as exc:
                logger.warning(
                    "Tesouro relay request error attempt=%d/%d: %s", n, attempts, _describe(exc)
                )
                raise Retry(exc) from exc
            if resp.status_code == 502 and resp.headers.get(RELAY_UNREACHABLE_HEADER) == "1":
                logger.warning("Tesouro relay HTTP 502 attempt=%d/%d: %s", n, attempts, resp.text[:200])
                raise Retry(_RelayUnreachable(f"relay HTTP 502: {resp.text[:200]}"))
            if resp.status_code in _RETRY_STATUSES:
                logger.warning("Tesouro relay HTTP %s attempt=%d/%d", resp.status_code, n, attempts)
                raise Retry(TesouroFetchError(f"Tesouro relay: HTTP {resp.status_code}"))
            if resp.status_code != 200:
                raise TesouroFetchError(
                    f"Tesouro relay: HTTP {resp.status_code}: {resp.text[:200]}"
                )
            logger.info("Tesouro Direto fetched through the relay (%s)",
                        resp.headers.get("x-relay-region", "unknown region"))
            return resp.content

        return await retry_async(
            attempt,
            attempts=attempts,
            backoff=linear(delay),
            exhausted=lambda last, n: (
                TesouroUnreachable
                if isinstance(last, (httpx.TransportError, _RelayUnreachable))
                else TesouroFetchError
            )(f"failed after {n} attempts: {_describe(last)}"),
        )


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _number(value: str) -> Decimal:
    """'1.234,56' or '1234,56' → Decimal('1234.56'). Raises on anything else."""
    text = value.strip().replace(".", "").replace(",", ".")
    if not text:
        raise ValueError("empty number")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def _parse_row(raw: Dict[str, str]) -> Dict[str, Any]:
    title = (raw["Tipo Titulo"] or "").strip()
    if not title:
        raise ValueError("empty Tipo Titulo")
    row: Dict[str, Any] = {"tipo_titulo": title}
    for header, column in FIELD_MAP.items():
        if column == "tipo_titulo":
            continue
        value = raw[header]
        if column in _DATES:
            row[column] = datetime.strptime(value.strip(), "%d/%m/%Y").date()
        elif column in _RATES:
            row[column] = _number(value)
        else:
            price = _number(value)
            if price < 0:
                raise ValueError(f"negative {header}: {value!r}")
            # 0,00 is the publisher's "not on sale" marker, never a price.
            row[column] = None if price == 0 else price
    return row


def parse_csv(raw: bytes, since: Optional[date] = None) -> Tuple[List[Dict[str, Any]], int]:
    """Parse the file into rows keyed on (tipo_titulo, data_vencimento, data_base).

    ``since`` keeps only rows whose ``data_base`` is on or after it. Returns
    ``(rows, dropped)``: a row whose date or number does not parse is dropped
    and counted, never coerced. A header that differs from the documented one
    raises, and so does a file with no data rows.
    """
    reader = csv.DictReader(io.StringIO(_decode(raw)), delimiter=";")
    header = [h.strip() for h in (reader.fieldnames or [])]
    if header != list(FIELD_MAP):
        raise TesouroFetchError(f"Tesouro Direto: unexpected header {header!r}")
    reader.fieldnames = header

    rows: List[Dict[str, Any]] = []
    dropped = 0
    seen = 0
    for raw_row in reader:
        seen += 1
        try:
            row = _parse_row(raw_row)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            dropped += 1
            logger.warning("Tesouro Direto: row %d dropped: %s", seen, exc)
            continue
        if since is not None and row["data_base"] < since:
            continue
        rows.append(row)
    if seen == 0:
        raise TesouroFetchError("Tesouro Direto: the file has a header and no rows")
    return rows, dropped
