"""Versioned buyback programmes. One transaction per snapshot (#1526)."""

from dataclasses import astuple

from psycopg2.extras import Json

from src.parsers.cia_recompra import MEMBERS, PARSER_VERSION, Snapshot, evidence
from src.store.cda_bancos import check_rehearsal_target
from src.store.fii_locacao import _insert as insert_exact

LABEL, TEST_DATABASE = "Share buybacks", "silo_buyback_test"
_HEAD = ("cnpj", "nome_companhia", "data_deliberacao", "data_final_prazo", "situacao", "tipo_operacao",
         "motivo", "finalidade_compra", "quantidade_acoes_ordinarias", "quantidade_acoes_preferenciais",
         "source_record", "row_hash")
_CHILDREN = {
    "quantidade": ("cvm_cia_recompra_quantidade", "uq_cia_recompra_quantidade",
                   ("tipo_acao", "classe_acao", "quantidade_circulacao", "quantidade_operacao")),
    "intermediario": ("cvm_cia_recompra_intermediario", "uq_cia_recompra_intermediario",
                      ("cnpj_intermediario", "intermediario")),
}
_KEYS = ("id_programa", "source_record", "row_hash")
CURRENT = """
    SELECT DISTINCT ON (p.id_programa)
           p.id, p.id_programa, p.quantity_rows, p.intermediary_rows, p.content_sha256,
           p.quantidade_acoes_ordinarias, p.quantidade_acoes_preferenciais
    FROM public.cvm_cia_recompra_programa p
    JOIN public.cvm_cia_recompra_release r ON r.id = p.release_id
    ORDER BY p.id_programa, r.first_observed_at DESC
"""


def check_target(client) -> None:
    with client.cursor() as cur:
        check_rehearsal_target(cur.connection.info.dsn_parameters, LABEL, TEST_DATABASE)


def current_programmes(cur) -> dict[int, tuple]:
    cur.execute(CURRENT)
    return {row[1]: row for row in cur.fetchall()}


def store_release(client, parsed: Snapshot, archive_sha256: str, source_url: str,
                  previous_id: int = 0, reviewed_losses: tuple = ()) -> int:
    """Accept one reviewed snapshot, or roll everything back. Returns accepted rows."""
    with client.cursor() as cur, cur.connection:
        check_rehearsal_target(cur.connection.info.dsn_parameters, LABEL, TEST_DATABASE)
        cur.execute("SELECT pg_advisory_xact_lock(1526)")
        return _store_locked(cur, parsed, archive_sha256, source_url, previous_id, reviewed_losses)


def _store_locked(cur, parsed: Snapshot, archive_sha256: str, source_url: str,
                  previous_id: int, reviewed_losses: tuple) -> int:
    if parsed.unattributed:
        raise ValueError("Share buyback rows without one programme, any programme may be incomplete")
    accepted = {kind: sum(len(p.rows[kind]) for p in parsed.programmes.values()) for kind in MEMBERS}
    cur.execute("""
        SELECT r.id, r.parser_version, r.archive_sha256
        FROM public.cvm_cia_recompra_release r ORDER BY r.first_observed_at DESC LIMIT 1
    """)
    prior = cur.fetchone()
    stored = current_programmes(cur)
    # A ZIP rebuilt around the same members is a new observation with no new programme state.
    if prior and prior[1:] == (PARSER_VERSION, archive_sha256):
        _reconcile(cur, parsed, stored)
        return sum(accepted.values())
    if (prior[0] if prior else 0) != previous_id:
        raise ValueError("Share buybacks stale predecessor, review the current release")
    absent = _absent(cur, parsed, stored, previous_id, reviewed_losses)
    cur.execute("""
        INSERT INTO public.cvm_cia_recompra_release
            (first_observed_at, archive_sha256, source_url, parser_version, programmes, receipt)
        VALUES (clock_timestamp(), %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT uq_cia_recompra_observation DO NOTHING RETURNING id
    """, (archive_sha256, source_url, PARSER_VERSION, len(parsed.programmes),
          Json(evidence(parsed, archive_sha256))))
    saved = cur.fetchone()
    if saved is None:
        raise ValueError("Share buybacks duplicate observation timestamp")
    release_id = saved[0]
    insert_exact(cur, "cvm_cia_recompra_member", "uq_cia_recompra_member",
                 ("release_id", "kind", "member_name", "member_sha256", "member_bytes",
                  "source_rows", "accepted_rows", "rejected_rows"),
                 [(release_id, kind, *astuple(member), accepted[kind], member.source_rows - accepted[kind])
                  for kind, member in parsed.members.items()])
    insert_exact(cur, "cvm_cia_recompra_reject", "uq_cia_recompra_reject",
                 ("release_id", "kind", "source_record", "row_hash", "reason", "id_programa"),
                 [(release_id, *astuple(reject)) for reject in parsed.rejects])
    insert_exact(cur, "cvm_cia_recompra_absence", "uq_cia_recompra_absence",
                 ("release_id", "id_programa"), [(release_id, key) for key in sorted(absent)])
    changed = [p for p in parsed.programmes.values()
               if p.id not in stored or stored[p.id][4] != p.content_sha256]
    insert_exact(cur, "cvm_cia_recompra_programa", "uq_cia_recompra_programa",
                 ("release_id", "id_programa", *_HEAD, "quantity_rows", "intermediary_rows", "content_sha256"),
                 [(release_id, p.id, *(p.head[c] for c in _HEAD), len(p.rows["quantidade"]),
                   len(p.rows["intermediario"]), p.content_sha256) for p in changed])
    stored = current_programmes(cur)
    for kind, (table, constraint, columns) in _CHILDREN.items():
        insert_exact(cur, table, constraint, ("version_id", *_KEYS, *columns),
                     [(stored[p.id][0], *(row[c] for c in (*_KEYS, *columns)))
                      for p in changed for row in p.rows[kind]])
    _reconcile(cur, parsed, stored)
    return sum(accepted.values())


def _absent(cur, parsed: Snapshot, stored: dict, previous_id: int, reviewed_losses: tuple) -> set[int]:
    """Programmes this file no longer lists. Refuse every loss nobody reviewed.

    The source has no version, so a shorter file can be a revision or a partial
    file. The reader cannot tell. A person names the programmes that lost lines
    or left the file, and absence is recorded as absence, never as cancellation.
    """
    absent = stored.keys() - parsed.programmes.keys() - {r.id_programa for r in parsed.rejects}
    cur.execute("SELECT id_programa FROM public.cvm_cia_recompra_absence WHERE release_id = %s", (previous_id,))
    lost = absent - {row[0] for row in cur.fetchall()}
    lost |= {p.id for p in parsed.programmes.values() if p.id in stored
             and (len(p.rows["quantidade"]) < stored[p.id][2] or len(p.rows["intermediario"]) < stored[p.id][3])}
    if lost != set(reviewed_losses):
        raise ValueError("Share buybacks lost lines or programmes. The receipt must name exactly these in "
                         f"reviewed_losses: {sorted(lost)}")
    return absent


def _reconcile(cur, parsed: Snapshot, stored: dict) -> None:
    """Every accepted programme is current, and each version holds its lines."""
    for key, programme in parsed.programmes.items():
        if key not in stored or stored[key][4] != programme.content_sha256:
            raise ValueError("Share buybacks reconciliation failed: current programme")
    count_rows(cur, stored)


def count_rows(cur, stored: dict) -> dict[str, int]:
    """Lines of the current versions per member. They must match what each version declares."""
    ids = [row[0] for row in stored.values()]
    counts = {"programa": len(ids)}
    for column, (kind, (table, _, _)) in zip((2, 3), _CHILDREN.items(), strict=True):
        cur.execute(f"SELECT version_id, count(*) FROM public.{table}"
                    " WHERE version_id = ANY(%s) GROUP BY version_id", (ids,))
        found = dict(cur.fetchall())
        counts[kind] = sum(found.values())
        # Per version. A missing line and an extra line elsewhere must not cancel out.
        if any(found.get(row[0], 0) != row[column] for row in stored.values()):
            raise ValueError(f"Share buybacks reconciliation failed: {table}")
    cur.execute("""
        SELECT version_id, sum(quantidade_operacao) FILTER (WHERE tipo_acao = 'ORDINÁRIAS'),
               sum(quantidade_operacao) FILTER (WHERE tipo_acao = 'PREFERENCIAIS')
        FROM public.cvm_cia_recompra_quantidade WHERE version_id = ANY(%s) GROUP BY 1
    """, (ids,))
    totals = {row[0]: row[1:] for row in cur.fetchall()}
    if any(totals.get(row[0], (None, None)) != row[5:7] for row in stored.values()):
        raise ValueError("Share buybacks reconciliation failed: authorised totals")
    return counts
