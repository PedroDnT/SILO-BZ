"""CIA_ABERTA ingest module — thin wrappers around declarative field maps.

W6 scope:
    ingest_cia_company  — cad_cia_aberta.csv -> cia_company
    ingest_cia_event    — ipe_cia_aberta_{year}.csv -> cia_event

W7 scope (ITR/DFP financial statements):
    ingest_cia_filing   — itr/dfp summary header CSV -> cia_filing
    ingest_cia_account  — itr/dfp scoped statement members -> cia_account
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterator, List, Optional, Sequence

from src.parsers.mapping import assert_map_matches, map_rows, row_hash
from src.parsers.field_maps import cia_company as _company
from src.parsers.field_maps import cia_event as _event
from src.parsers.field_maps import cia_account as _account
from src.parsers.field_maps import cia_filing as _filing
from src.parsers.field_maps import cia_fca_valor_mobiliario as _ticker
from src.parsers.field_maps import cia_fre_outro_valor_mobiliario as _fre_ovm
from src.parsers.streaming import RAGGED_ROW, batched
from src.pipeline.mapped_ingest import ingest_mapped_rows
from src.store.pg_client import upsert_rows

logger = logging.getLogger(__name__)

# ESCALA_MOEDA -> multiplier to convert VL_CONTA into absolute reais.
# CVM statements are usually shipped in MIL (thousands); UNIDADE is as-is.
_MONEY_SCALE: Dict[str, float] = {
    "MIL": 1_000.0,
    "MILHAO": 1_000_000.0,
    "MILHÃO": 1_000_000.0,
    "UNIDADE": 1.0,
}


def _scale_factor(escala_moeda: Optional[str]) -> float:
    """Return the multiplier for an ESCALA_MOEDA token (default 1, with a warn)."""
    if not escala_moeda:
        return 1.0
    key = escala_moeda.strip().upper()
    factor = _MONEY_SCALE.get(key)
    if factor is None:
        logger.warning("cia_account: unknown ESCALA_MOEDA %r — treating as ×1", escala_moeda)
        return 1.0
    return factor


# Per-share lines of the income statement (earnings per share: 3.99 and every
# account under it, e.g. 3.99.01.02 for ON basic). The source publishes them in
# reais per share whatever ESCALA_MOEDA the filing declares, so they are stored
# as published and never multiplied (#1115). vl_conta is unconstrained numeric
# since migration 89, so every published decimal is kept.
_PER_SHARE_ROOT = "3.99"


def _is_per_share_account(cd_conta: Optional[str]) -> bool:
    """True for ``3.99`` and anything under ``3.99.``; ``3.990`` and ``3.9`` are not."""
    if not cd_conta:
        return False
    return cd_conta == _PER_SHARE_ROOT or cd_conta.startswith(_PER_SHARE_ROOT + ".")


def ingest_cia_company(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert CAD rows into cia_company.

    Rows missing the primary key (cd_cvm) are dropped silently — the source
    CSV is a flat registry and CVM occasionally publishes blank stubs.

    CVM publishes one CAD row per market a company is registered in, and the
    rows differ only in TP_MERC (107 of 2,567 companies on 2026-10-04, #354).
    They become one row whose ``tp_merc`` holds every published market,
    distinct and sorted (NULL when all are blank). Rows of one cd_cvm that
    differ in anything else raise: that would mean CAD changed its grain, and
    keeping one of them would drop the others silently.

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher.fetch('cia_aberta', 'cad')

    Returns:
        number of rows upserted
    """
    by_cd_cvm: Dict[str, Dict[str, Any]] = {}
    markets: Dict[str, set] = {}

    assert_map_matches(raw_rows, _company.FIELD_MAP, dataset="cia/cad", required=("cd_cvm",))
    for row, typed, residual in map_rows(raw_rows, _company.FIELD_MAP):

        if not typed.get("cd_cvm"):
            continue

        market = (residual.pop("TP_MERC", None) or "").strip()
        typed["raw"] = residual
        cd_cvm = typed["cd_cvm"]
        seen = by_cd_cvm.get(cd_cvm)
        if seen is None:
            by_cd_cvm[cd_cvm] = typed
            markets[cd_cvm] = set()
        elif seen != typed:
            differ = sorted(
                k for k in set(seen) | set(typed) if k != "raw" and seen.get(k) != typed.get(k)
            ) + sorted(
                k
                for k in set(seen["raw"]) | set(typed["raw"])
                if seen["raw"].get(k) != typed["raw"].get(k)
            )
            raise ValueError(
                f"cia_company: CAD rows for cd_cvm {cd_cvm} differ beyond TP_MERC "
                f"(in {differ}); refusing to keep one of them"
            )
        if market:
            markets[cd_cvm].add(market)

    if not by_cd_cvm:
        return 0

    records: List[Dict[str, Any]] = []
    for cd_cvm, typed in by_cd_cvm.items():
        typed["tp_merc"] = sorted(markets[cd_cvm]) or None
        records.append(typed)

    return upsert_rows(
        conn,
        _company.TABLE,
        records,
        conflict_columns=",".join(_company.CONFLICT),
    )


def ingest_cia_event(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert IPE rows into cia_event.

    cia_event NOT NULL columns: cd_cvm. The natural key is
    (protocolo, versao); rows missing any key component are dropped because
    they cannot be upserted idempotently. The number dropped is logged so
    protocol-less source eras cannot hide inside a partially successful slice.

    Note: cia_event does NOT have a ``raw`` JSONB column in the DDL, so we
    only emit typed columns here (no residual storage).

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher.fetch('cia_aberta', 'ipe', year=Y)

    Returns:
        number of rows upserted
    """
    def _log_drops(total: int, kept: int) -> None:
        unkeyable_rows = total - kept
        if unkeyable_rows:
            logger.warning(
                "cia_event: dropped %d of %d IPE source row(s) without a complete "
                "natural key (cd_cvm, protocolo, versao); these filings remain "
                "unkeyable",
                unkeyable_rows,
                total,
            )

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_event.FIELD_MAP,
        table=_event.TABLE,
        conflict=_event.CONFLICT,
        dataset="cia/ipe",
        required=("cd_cvm", "protocolo", "versao"),
        keep_raw=False,
        require_truthy=("cd_cvm", "protocolo"),
        require_not_none=("versao",),
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_cia_ticker(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert FCA valores-mobiliários rows into cia_ticker.

    This is the published CNPJ↔ticker map. Natural key
    (cnpj_cia, data_refer, versao, valor_mobiliario, codneg, mercado,
    sigla_classe, dt_inicio_neg, dt_inicio_list) with
    NULLS NOT DISTINCT — codneg CAN be NULL (unlisted securities) and those
    rows are kept; the vw_company_ticker bridge skips them. Rows without a
    CNPJ or reference date cannot be keyed and are dropped (never coerced).

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher.fetch('cia_aberta',
                     'fca_valor_mobiliario', year=Y)

    Returns:
        number of rows upserted
    """
    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any]:
        if typed.get("versao") is None:
            typed["versao"] = 1
        # Tickers are upper-case on the B3 tape; normalise the published code
        # the same way so vw_company_ticker joins b3_cotahist.codneg cleanly.
        if typed.get("codneg"):
            typed["codneg"] = typed["codneg"].strip().upper() or None
        return typed

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=_ticker.FIELD_MAP,
        table=_ticker.TABLE,
        conflict=_ticker.CONFLICT,
        dataset="cia/fca_valor_mobiliario",
        required=("cnpj_cia", "data_refer"),
        require_truthy=("cnpj_cia",),
        require_not_none=("data_refer",),
        transform=_prepare,
        upsert=upsert_rows,
    )


def ingest_cia_fre_outro_valor_mobiliario(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """Parse and upsert FRE "outros valores mobiliários" rows (#1164).

    One row per debt issue (debentures, commercial notes, CRI, ...) of a
    listed company, every FRE version. The source has no unique row key, so
    the natural key ends in ``row_hash`` over the source row. Exact repeated
    rows share a hash and collapse into one; the count is logged. Rows with
    no CNPJ, reference date, version or document id cannot be keyed and are
    dropped (never guessed).

    Args:
        conn      -- _PgClient instance
        raw_rows  -- rows from CVMFetcher.fetch('cia_aberta',
                     'fre_outro_valor_mobiliario', year=Y)

    Returns:
        number of rows upserted
    """
    assert_map_matches(
        raw_rows, _fre_ovm.FIELD_MAP, dataset="cia/fre_outro_valor_mobiliario",
        required=("cnpj_cia", "data_refer", "versao", "id_documento"),
    )
    by_key: Dict[tuple, Dict[str, Any]] = {}
    dropped = 0
    ragged = 0
    for row, typed, residual in map_rows(raw_rows, _fre_ovm.FIELD_MAP):
        if row.get(RAGGED_ROW):
            ragged += 1
            continue
        if (not typed.get("cnpj_cia") or typed.get("data_refer") is None
                or typed.get("versao") is None or not typed.get("id_documento")):
            dropped += 1
            continue
        typed["row_hash"] = row_hash(row)
        typed["raw"] = residual
        by_key[tuple(typed[c] for c in _fre_ovm.CONFLICT)] = typed
    repeats = len(raw_rows) - ragged - dropped - len(by_key)
    if ragged:
        logger.warning(
            "cia/fre_outro_valor_mobiliario: %d source lines that are not a whole row "
            "dropped (a cell broken over lines, or a wrong field count)", ragged,
        )
    if dropped or repeats:
        logger.info(
            "cia/fre_outro_valor_mobiliario: %d rows without a key dropped, "
            "%d exact repeats collapsed", dropped, repeats,
        )
    if not by_key:
        return 0
    return upsert_rows(
        conn,
        _fre_ovm.TABLE,
        list(by_key.values()),
        conflict_columns=",".join(_fre_ovm.CONFLICT),
    )


def ingest_cia_filing(conn: Any, summary_rows: List[Dict[str, Any]], doc_type: str) -> int:
    """Parse and upsert ITR/DFP summary-header rows into cia_filing.

    The summary member (e.g. dfp_cia_aberta_2024.csv) carries one row per filing
    with the document id, receipt date and download link. ``doc_type`` (itr|dfp)
    is injected — it is not a CSV column.

    cia_filing has no ``raw`` column, so residual fields are discarded. Rows
    missing cd_cvm or dt_refer are dropped (cannot be upserted on the natural key).
    A missing versao stays NULL (never guessed); uq_cia_filing is NULLS NOT
    DISTINCT (migration 50), so such a row still upserts idempotently.

    Args:
        conn         -- _PgClient instance
        summary_rows -- rows from the CIAMember whose grupo == "_summary"
        doc_type     -- "itr" or "dfp"

    Returns:
        number of rows upserted
    """
    return ingest_mapped_rows(
        conn,
        summary_rows,
        field_map=_filing.FIELD_MAP,
        table=_filing.TABLE,
        conflict=_filing.CONFLICT,
        dataset=f"cia/{doc_type} summary",
        required=("cd_cvm", "dt_refer"),
        keep_raw=False,
        extra_fields={"doc_type": doc_type},
        require_truthy=("cd_cvm",),
        require_not_none=("dt_refer",),
        upsert=upsert_rows,
    )


# Rows of one member held before an upsert. upsert_rows chunks at 1000 per
# statement anyway; this only bounds the typed copy kept in Python.
_ACCOUNT_FLUSH_ROWS = 5000


def _account_records(member: Any, doc_type: str) -> Iterator[dict[str, Any]]:
    for _, typed, residual in map_rows(member.rows, _account.FIELD_MAP):
        typed["grupo"] = member.grupo
        typed["escopo"] = member.escopo
        typed["doc_type"] = doc_type
        typed["raw"] = residual

        if (
            not typed.get("cd_cvm")
            or not typed.get("cd_conta")
            or typed.get("dt_refer") is None
        ):
            continue

        # Money lines go to absolute reais. A per-share line already is in
        # reais per share, so it keeps the published value; escala_moeda is
        # stored as published either way.
        if typed.get("vl_conta") is not None and not _is_per_share_account(typed["cd_conta"]):
            typed["vl_conta"] = typed["vl_conta"] * _scale_factor(typed.get("escala_moeda"))

        yield typed


def ingest_cia_account(conn: Any, members: Sequence[Any], doc_type: str) -> int:
    """Parse and upsert ITR/DFP line-item rows into cia_account.

    Iterates the scoped statement members (BPA/BPP/DRE/DFC_*/DMPL/DRA/DVA × con/ind)
    of an ITR or DFP yearly ZIP. For each member, ``grupo`` and ``escopo`` come
    from the member name (CIAFetcher), ``doc_type`` from the call argument, and the
    remaining columns from the declarative field map. ``VL_CONTA`` is scaled to
    absolute reais via ESCALA_MOEDA (e.g. MIL → ×1000); the original escala_moeda
    string is preserved for audit. The per-share accounts (``3.99`` and under,
    earnings per share) are the exception: they are published in reais per share
    and stored unscaled, with ``escala_moeda`` still as published (#1115).
    Unmapped CSV fields fall through to ``raw``; ``VL_CONTA`` is mapped, so
    ``raw`` holds no copy of it.

    Non-account members (``_summary`` header, composicao_capital, parecer) are
    skipped — they have ``escopo is None`` (``is_account_data`` False) and are
    routed to cia_filing or left to their own slices (cia_share_count,
    cia_parecer). Rows missing cd_cvm, cd_conta or dt_refer are
    dropped (cannot be upserted on the natural key / would violate NOT NULL).

    Typed rows are upserted every ``_ACCOUNT_FLUSH_ROWS`` rows and at the end of
    each member, so the typed copy of a member never has to exist in full next
    to its parsed rows. A small member is one upsert call.

    Args:
        conn     -- _PgClient instance
        members  -- CIAMember sequence from CIAFetcher.fetch_zip_members(doc_type, year)
        doc_type -- "itr" or "dfp"

    Returns:
        total number of rows upserted across all account members
    """
    total = 0

    account_members = [m for m in members if getattr(m, "is_account_data", False)]
    # Check every member's header before the first upsert, so a drifted member
    # fails the slice without the members before it having landed.
    for member in account_members:
        assert_map_matches(
            member.rows, _account.FIELD_MAP,
            dataset=f"cia/{doc_type} {getattr(member, 'member_name', member.grupo)}",
            required=("cd_cvm", "cd_conta", "dt_refer"),
        )

    for member in account_members:
        for records in batched(_account_records(member, doc_type), _ACCOUNT_FLUSH_ROWS):
            total += upsert_rows(conn, _account.TABLE, records, conflict_columns=",".join(_account.CONFLICT))

    return total


# ---------------------------------------------------------------------------
# Share counts and free float (#1161)
# ---------------------------------------------------------------------------

def _ingest_cia_counts(
    conn: Any, raw_rows: List[Dict[str, Any]], fm: Any, dataset: str,
    date_col: str, extra: Optional[Dict[str, Any]] = None,
) -> int:
    """Map, validate and upsert one share-count CSV (composição or FRE).

    A row with no valid 14-digit CNPJ or no reference date cannot be keyed and
    is dropped and counted, never coerced. A share count below zero is not a
    count: the row is dropped too. A missing Versao stays NULL (the unique
    index is NULLS NOT DISTINCT), never set to a guessed 1.
    """
    from src.parsers.validation import validate_cnpj

    def _prepare(typed: Dict[str, Any], _residual: Dict[str, Any], _row: Dict[str, Any]) -> Dict[str, Any] | None:
        cnpj = typed.get("cnpj_cia")
        counts = [v for k, v in typed.items() if k.startswith(("qt_", "n_acionistas_")) and v is not None]
        if not cnpj or not validate_cnpj(cnpj) or typed.get(date_col) is None or any(v < 0 for v in counts):
            return None
        return typed

    def _log_drops(total: int, kept: int) -> None:
        dropped = total - kept
        if dropped:
            logger.warning("%s: dropped %d of %d rows (no valid CNPJ or date, or a negative count)",
                           dataset, dropped, total)

    return ingest_mapped_rows(
        conn,
        raw_rows,
        field_map=fm.FIELD_MAP,
        table=fm.TABLE,
        conflict=fm.CONFLICT,
        dataset=dataset,
        required=("cnpj_cia", date_col),
        extra_fields=extra,
        transform=_prepare,
        on_complete=_log_drops,
        upsert=upsert_rows,
    )


def ingest_cia_share_count(conn: Any, raw_rows: List[Dict[str, Any]], doc_type: str) -> int:
    """ITR / DFP composição do capital rows -> cia_share_count (doc_type itr | dfp)."""
    from src.parsers.field_maps import cia_composicao_capital as _cc

    if doc_type not in ("itr", "dfp"):
        raise ValueError(f"cia_share_count: doc_type must be itr or dfp, not {doc_type!r}")
    return _ingest_cia_counts(conn, raw_rows, _cc, f"cia/{doc_type}_composicao_capital",
                              "dt_refer", {"doc_type": doc_type})


def ingest_cia_fre_capital(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """FRE capital social rows -> cia_fre_capital."""
    from src.parsers.field_maps import cia_fre_capital_social as _cap

    return _ingest_cia_counts(conn, raw_rows, _cap, "cia/fre_capital_social", "data_refer")


def ingest_cia_fre_free_float(conn: Any, raw_rows: List[Dict[str, Any]]) -> int:
    """FRE distribuição do capital rows -> cia_fre_free_float."""
    from src.parsers.field_maps import cia_fre_distribuicao_capital as _ff

    return _ingest_cia_counts(conn, raw_rows, _ff, "cia/fre_distribuicao_capital", "data_refer")
