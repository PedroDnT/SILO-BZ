"""One inspected buyback snapshot per rehearsal. No production dispatcher (#1527)."""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from src.fetchers.conditional import UNCHANGED_PREFIX
from src.parsers.cia_recompra import MEMBERS, PARSER_VERSION
from src.pipeline.bank_month import local_target as _local_target
from src.pipeline.lease_year import CONFLICTS
from src.store.cia_recompra import LABEL, TEST_DATABASE, count_rows, current_programmes

DOC_TYPE = "recompra_acoes"
_BRASILIA = ZoneInfo("America/Sao_Paulo")


def local_target(url: str) -> None:
    _local_target(url, LABEL, TEST_DATABASE)


def check_receipt(pin) -> dict:
    """The reviewed output of scripts.audit_cia_recompra for exactly one file."""
    members = pin.get("members") if isinstance(pin, dict) else None
    losses = pin.get("reviewed_losses", []) if isinstance(pin, dict) else None
    if (not isinstance(members, dict) or members.keys() != MEMBERS.keys()
            or pin.get("parser_version") != PARSER_VERSION or pin.get("unattributed_rows") != 0
            or type(pin.get("previous_id", 0)) is not int or pin.get("previous_id", 0) < 0
            or not isinstance(losses, list) or not all(type(key) is int for key in losses)
            or not all(re.fullmatch("[0-9a-f]{64}", str(sha))
                       for sha in (pin.get("archive_sha256"), *(m.get("sha256") for m in members.values())))):
        raise ValueError(f"{LABEL} require the reviewed audit JSON of that snapshot")
    return pin


def plan(args, url: str) -> dict:
    """Validate every boundary before opening a connection or fetching bytes."""
    local_target(url)
    if (args.entity != "cia_aberta" or args.doc_type != DOC_TYPE or not args.cvm_only
            or any(getattr(args, key, None) not in (None, False)
                   for key in (*CONFLICTS, "fii_receipt", "fii_archive"))):
        raise ValueError(f"{LABEL} require only --cvm-only --entity cia_aberta")
    if args.start_year != 2019 or args.end_year is not None:
        raise ValueError(f"{LABEL} have one file for all years, give no year")
    return check_receipt(json.loads(args.buyback_receipt or "{}"))


def snapshot_due(last_checked: datetime | None, now: datetime) -> bool:
    """One request per Brasília day, whatever the history. No scheduled I/O.

    The source rewrites one file each night with every programme since 1997, so
    a request per historical year would fetch the same bytes again.
    """
    return last_checked is None or last_checked.astimezone(_BRASILIA).date() < now.astimezone(_BRASILIA).date()


def release_health(client) -> dict:
    """Reconcile the latest accepted state with its receipts, and say when the source was last asked."""
    with client.cursor() as cur:
        cur.execute("""
            SELECT r.id, r.first_observed_at, r.source_url,
                   (SELECT count(DISTINCT j.id_programa) FROM public.cvm_cia_recompra_reject j
                    WHERE j.release_id = r.id),
                   (SELECT count(*) FROM public.cvm_cia_recompra_absence a WHERE a.release_id = r.id),
                   -- Only an answer of the server is a check: 304, or a tracked download.
                   -- The audit row of a load does not say if it read a local file.
                   greatest((SELECT max(l.finished_at) FROM public.cvm_ingest_log l
                             WHERE l.entity = 'cia_aberta' AND l.doc_type = %s
                               AND l.status = 'skipped' AND l.error_msg LIKE %s),
                            (SELECT max(v.verified_at) FROM public.cvm_source_validator v
                             WHERE v.entity = 'cia_aberta' AND v.doc_type = %s)),
                   r.receipt
            FROM public.cvm_cia_recompra_release r ORDER BY r.first_observed_at DESC LIMIT 1
        """, (DOC_TYPE, UNCHANGED_PREFIX + "%", DOC_TYPE))
        release = cur.fetchone()
        if not release:
            return {"status": "unloaded"}
        programmes = current_programmes(cur)
        rows = count_rows(cur, programmes)
    return {"status": "ok", "release_id": release[0], "first_observed_at": release[1],
            "source_url": release[2], "programmes": len(programmes), "held_programmes": release[3],
            "absent_programmes": release[4], "last_checked_at": release[5],
            "receipt": release[6], "rows": rows}


def forget_validator(client, new_bytes: bool) -> None:
    """A 304 answers for the file its validator names and the parser that read it.

    New bytes, from a file or from the server, or another parser version, make the
    stored validator worthless. Drop it before the new bytes are stored. Only the
    load that just finished may record one, so a 304 means the current release. One rehearsal runs at a time.
    """
    with client.cursor() as cur, cur.connection:
        cur.execute("""
            DELETE FROM public.cvm_source_validator WHERE entity = 'cia_aberta' AND doc_type = %s
              AND (%s OR %s IS DISTINCT FROM (SELECT parser_version FROM public.cvm_cia_recompra_release
                                              ORDER BY first_observed_at DESC LIMIT 1))
        """, (DOC_TYPE, new_bytes, PARSER_VERSION))


def confirm(client, receipt: dict, accepted_rows: int, skips) -> None:
    """The current release is the reviewed file, loaded now or answered as unchanged.

    An unchanged answer brings no bytes to recompute, so every hash and count of
    the receipt must equal what was recomputed when that release was stored.
    """
    health = release_health(client)
    unchanged = any(UNCHANGED_PREFIX in skip for skip in skips)
    if (health["status"] != "ok" or not (accepted_rows or unchanged)
            or health["receipt"]["parser_version"] != PARSER_VERSION
            or any(receipt.get(key) != value for key, value in health["receipt"].items())):
        raise ValueError(f"{LABEL}: no confirmed release")
