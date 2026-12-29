"""Immutable, complete monthly bank disclosures. One transaction per member."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import batched

from psycopg2.extras import Json, execute_values

from src.parsers.fi_cda_bancos import PARSER_VERSION, positions


def check_rehearsal_target(params: dict, label: str = "BLC_5",
                           dbname: str = "silo_blc5_test") -> None:
    """Check both the planned URL and the effective parameters of pooled connections."""
    if (params.get("host") not in ("127.0.0.1", "::1")
            or params.get("dbname") != dbname
            or params.get("hostaddr") or params.get("service")):
        raise ValueError(f"{label} rehearsal requires an explicit loopback {dbname} database")


@dataclass(frozen=True)
class Release:
    period: date
    archive_sha256: str
    member_sha256: str
    member: str
    source_url: str
    source_rows: int
    fund_count: int
    reported_brl: Decimal | None
    previous_id: int = 0


_COLUMNS = (
    "period", "source_record", "row_hash", "cnpj", "fund_as_filed", "tp_fundo",
    "dt_comptc", "dt_confid_aplic", "cnpj_emissor", "issuer_as_filed", "emissor",
    "tp_aplic", "tp_ativo", "tp_negoc", "cd_ativo", "cd_isin", "vl_merc_pos_final",
    "dt_venc", "titulo_posfx", "cd_indexador_posfx", "ds_indexador_posfx",
    "pr_indexador_posfx", "pr_cupom_posfx", "pr_taxa_prefx", "risco_emissor",
    "ag_risco", "dt_risco", "grau_risco",
)


def _record(row):
    # Never persist a possible CPF or a name attached to a malformed ID.
    if not row["cnpj_emissor"]:
        row["emissor"] = row["issuer_as_filed"] = None
    raw = {k: str(v) for k, v in row.items()
           if k not in _COLUMNS and k != "raw" and v is not None}
    return (*(row[key] for key in _COLUMNS), Json(raw))


def _check(cur, release_id, r):
    cur.execute("""
        SELECT count(*), count(distinct cnpj), sum(vl_merc_pos_final),
               count(*) FILTER (WHERE cnpj_emissor IS NULL)
        FROM public.cvm_fi_cda_bancos WHERE release_id = %s
    """, (release_id,))
    count, holders, amount, unresolved = cur.fetchone()
    if (count, holders, amount) != (r.source_rows, r.fund_count, r.reported_brl):
        raise ValueError("BLC_5 reconciliation failed: rows, holders or BRL")
    return unresolved


def store_release(client, r: Release, payload: bytes) -> int:
    """Reject stale writers after the month lock, including stale A after B.

    The reviewed receipt pins the complete source independently of parsing.
    A fund disappearing altogether cannot distinguish withdrawal from omission.
    Refuse the entire release in that case. Removed positions within a filing
    need no deletion because readers choose exactly one accepted release.
    """
    with client.cursor() as cur, cur.connection:
        check_rehearsal_target(cur.connection.info.dsn_parameters)
        cur.execute("SELECT pg_advisory_xact_lock(1523, %s)", (r.period.toordinal(),))
        return _store_locked(cur, r, payload)


def _store_locked(cur, r: Release, payload: bytes) -> int:
    """Caller owns the transaction, target validation and monthly writer lock."""
    cur.execute("""
        SELECT id, member_sha256, parser_version, unresolved_rows,
               EXISTS (SELECT FROM public.cvm_fi_cda_bancos_withdrawal w
                       WHERE w.release_id = r.id)
        FROM public.cvm_fi_cda_bancos_release r WHERE period = %s
        ORDER BY first_observed_at DESC LIMIT 1
    """, (r.period,))
    prior = cur.fetchone()
    if prior and prior[4]:
        raise ValueError("BLC_5 withdrawn release requires separate review")
    if prior and prior[1:3] == (r.member_sha256, PARSER_VERSION):
        if _check(cur, prior[0], r) != prior[3]:
            raise ValueError("BLC_5 replay differs from accepted receipt")
        return r.source_rows
    if (prior[0] if prior else 0) != r.previous_id:
        raise ValueError("BLC_5 stale predecessor, review the current release")
    # Stage without a release ID until the last
    # source record has passed validation. Temp data dies on commit/rollback.
    cur.execute("""CREATE TEMP TABLE bank_stage
                   (LIKE public.cvm_fi_cda_bancos) ON COMMIT DROP""")
    columns = ", ".join((*_COLUMNS, "raw"))
    rows = (_record(row) for row in positions(payload, r.period))
    for batch in batched(rows, 1000):
        execute_values(cur, f"INSERT INTO pg_temp.bank_stage (release_id, {columns}) VALUES %s",
                       [(0, *record) for record in batch], page_size=1000)
    if prior:
        cur.execute("""
            SELECT cnpj FROM public.cvm_fi_cda_bancos WHERE release_id = %s
            EXCEPT SELECT cnpj FROM pg_temp.bank_stage LIMIT 1
        """, (prior[0],))
        if cur.fetchone():
            raise ValueError("BLC_5 missing previously observed fund")
    cur.execute("""
        INSERT INTO public.cvm_fi_cda_bancos_release
          (period, first_observed_at, archive_sha256, member_sha256, member_name,
           source_url, parser_version, source_rows, fund_count, reported_brl, unresolved_rows)
        SELECT %s, clock_timestamp(), %s, %s, %s, %s, %s, %s, %s, %s,
               count(*) FILTER (WHERE cnpj_emissor IS NULL)
        FROM pg_temp.bank_stage
        ON CONFLICT ON CONSTRAINT uq_bancos_observation DO NOTHING RETURNING id
    """, (r.period, r.archive_sha256, r.member_sha256, r.member, r.source_url,
          PARSER_VERSION, r.source_rows, r.fund_count, r.reported_brl))
    saved = cur.fetchone()
    if saved is None:
        raise ValueError("BLC_5 duplicate observation timestamp")
    cur.execute(f"""
        INSERT INTO public.cvm_fi_cda_bancos (release_id, {columns})
        SELECT %s, {columns} FROM pg_temp.bank_stage
        ON CONFLICT ON CONSTRAINT uq_bancos_occurrence DO NOTHING
    """, saved)
    if cur.rowcount != r.source_rows:
        raise ValueError("BLC_5 unexpected occurrence count")
    _check(cur, saved[0], r)
    return r.source_rows
