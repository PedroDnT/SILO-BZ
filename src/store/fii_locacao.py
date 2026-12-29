"""Versioned FII rental filings. One transaction per yearly archive (#1525)."""

from dataclasses import astuple

from psycopg2.extras import execute_values

from src.parsers.fii_locacao import MEMBERS, PARSER_VERSION, Archive
from src.store.cda_bancos import check_rehearsal_target

LABEL, TEST_DATABASE = "FII rental members", "silo_fii_test"
_CHILDREN = {
    "inquilino": ("cvm_fii_inquilino_setor", "uq_fii_inquilino_occurrence",
                  ("nome_imovel", "setor_atuacao", "pr_receita_imovel", "pr_receitas_fii")),
    "contrato": ("cvm_fii_contrato_locacao", "uq_fii_contrato_occurrence",
                 ("nome_endereco_imovel", "caracteristicas_contratuais")),
}
_KEYS = ("cnpj", "data_referencia", "versao", "source_record", "row_hash")
CURRENT_FILINGS = """
    SELECT DISTINCT ON (f.cnpj, f.data_referencia)
           f.id, f.cnpj, f.data_referencia, f.versao, f.tenant_rows, f.contract_rows, f.content_sha256
    FROM public.cvm_fii_locacao_filing f
    JOIN public.cvm_fii_locacao_release r ON r.id = f.release_id
    WHERE r.archive_year = %s
    ORDER BY f.cnpj, f.data_referencia, r.first_observed_at DESC
"""


def check_target(client) -> None:
    with client.cursor() as cur:
        check_rehearsal_target(cur.connection.info.dsn_parameters, LABEL, TEST_DATABASE)


def current_filings(cur, year: int) -> dict:
    cur.execute(CURRENT_FILINGS, (year,))
    return {(row[1], row[2]): row for row in cur.fetchall()}


def store_release(client, parsed: Archive, archive_sha256: str, source_url: str,
                  previous_id: int = 0) -> int:
    """Accept one reviewed observation, or roll everything back. Returns accepted rows."""
    with client.cursor() as cur, cur.connection:
        check_rehearsal_target(cur.connection.info.dsn_parameters, LABEL, TEST_DATABASE)
        cur.execute("SELECT pg_advisory_xact_lock(1525, %s)", (parsed.year,))
        return _store_locked(cur, parsed, archive_sha256, source_url, previous_id)


def _store_locked(cur, parsed: Archive, archive_sha256: str, source_url: str, previous_id: int) -> int:
    if parsed.unattributed:
        raise ValueError("FII rental rows without a usable fund or date, any filing may be incomplete")
    accepted = {kind: sum(len(f.rows[kind]) for f in parsed.filings.values()) for kind in MEMBERS}
    cur.execute("""
        SELECT r.id, r.parser_version,
               (SELECT jsonb_object_agg(m.kind, m.member_sha256)
                FROM public.cvm_fii_locacao_member m WHERE m.release_id = r.id)
        FROM public.cvm_fii_locacao_release r WHERE r.archive_year = %s
        ORDER BY r.first_observed_at DESC LIMIT 1
    """, (parsed.year,))
    prior = cur.fetchone()
    hashes = {kind: member.sha256 for kind, member in parsed.members.items()}
    stored = current_filings(cur, parsed.year)
    if prior and prior[1:] == (PARSER_VERSION, hashes):
        _reconcile(cur, parsed, stored)
        return sum(accepted.values())
    if (prior[0] if prior else 0) != previous_id:
        raise ValueError("FII rental stale predecessor, review the current release")
    changed = _changed(parsed, stored)
    cur.execute("""
        INSERT INTO public.cvm_fii_locacao_release
            (archive_year, first_observed_at, archive_sha256, source_url, parser_version, filings)
        VALUES (%s, clock_timestamp(), %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT uq_fii_locacao_observation DO NOTHING RETURNING id
    """, (parsed.year, archive_sha256, source_url, PARSER_VERSION, len(parsed.filings)))
    saved = cur.fetchone()
    if saved is None:
        raise ValueError("FII rental duplicate observation timestamp")
    release_id = saved[0]
    _insert(cur, "cvm_fii_locacao_member", "uq_fii_locacao_member",
            ("release_id", "kind", "member_name", "member_sha256", "member_bytes",
             "source_rows", "accepted_rows", "rejected_rows"),
            [(release_id, kind, *astuple(member), accepted[kind], member.source_rows - accepted[kind])
             for kind, member in parsed.members.items()])
    _insert(cur, "cvm_fii_locacao_reject", "uq_fii_locacao_reject",
            ("release_id", "kind", "source_record", "row_hash", "reason", "cnpj", "data_referencia"),
            [(release_id, *astuple(reject)) for reject in parsed.rejects])
    _insert(cur, "cvm_fii_locacao_filing", "uq_fii_locacao_filing",
            ("release_id", "cnpj", "data_referencia", "versao", "tenant_rows", "contract_rows",
             "content_sha256"),
            [(release_id, f.cnpj, f.data_referencia, f.versao, len(f.rows["inquilino"]),
              len(f.rows["contrato"]), f.content_sha256) for f in changed])
    stored = current_filings(cur, parsed.year)
    for kind, (table, constraint, columns) in _CHILDREN.items():
        _insert(cur, table, constraint, ("filing_id", *_KEYS, *columns),
                [(stored[f.cnpj, f.data_referencia][0], *(row[c] for c in (*_KEYS, *columns)))
                 for f in changed for row in f.rows[kind]])
    _reconcile(cur, parsed, stored)
    return sum(accepted.values())


def _changed(parsed: Archive, stored: dict) -> list:
    """The filings to write. Refuse an archive that lost evidence without a version."""
    held = {(r.cnpj, r.data_referencia) for r in parsed.rejects}
    if missing := stored.keys() - parsed.filings.keys() - held:
        raise ValueError(f"FII rental archive misses {len(missing)} previously observed filing(s)")
    changed = []
    for key, filing in parsed.filings.items():
        before = stored.get(key)
        if before and before[6] == filing.content_sha256:
            continue
        # A new version may withdraw lines or a whole member. The same version may not.
        if before and before[3] == filing.versao and any(
                len(filing.rows[kind]) < old for kind, old in zip(MEMBERS, before[4:6], strict=True)):
            raise ValueError("FII rental filing lost rows without a new version")
        changed.append(filing)
    return changed


def _insert(cur, table: str, constraint: str, columns: tuple, rows: list) -> None:
    if not rows:
        return
    stored = execute_values(
        cur, f"INSERT INTO public.{table} ({', '.join(columns)}) VALUES %s"
             f" ON CONFLICT ON CONSTRAINT {constraint} DO NOTHING RETURNING 1",
        rows, page_size=1000, fetch=True)
    if len(stored) != len(rows):
        raise ValueError(f"FII rental unexpected {table} row count")


def _reconcile(cur, parsed: Archive, stored: dict) -> None:
    """Every accepted filing is current, and each current filing holds its rows."""
    for key, filing in parsed.filings.items():
        if key not in stored or stored[key][6] != filing.content_sha256:
            raise ValueError("FII rental reconciliation failed: current filing")
    count_rows(cur, stored)


def count_rows(cur, stored: dict) -> dict[str, int]:
    """Rows of the current filings per member. They must match what each filing declares."""
    ids = [row[0] for row in stored.values()]
    counts = {}
    for column, (kind, (table, _, _)) in zip((4, 5), _CHILDREN.items(), strict=True):
        cur.execute(f"SELECT filing_id, count(*) FROM public.{table}"
                    " WHERE filing_id = ANY(%s) GROUP BY filing_id", (ids,))
        found = dict(cur.fetchall())
        counts[kind] = sum(found.values())
        # Per filing. A missing row and an extra row elsewhere must not cancel out.
        if any(found.get(row[0], 0) != row[column] for row in stored.values()):
            raise ValueError(f"FII rental reconciliation failed: {table}")
    return counts
