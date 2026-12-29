"""Daily collector of RJ case document links from administrador judicial sites (#845).

    python -m src.pipeline.ingest_rj                 # every site in the dated plan
    python -m src.pipeline.ingest_rj --site cataliseaj.com.br

For each site: read its case list pages, open every case page, keep the case
when the page shows a CNJ process number, and keep every document link on it.
Links only; no file is downloaded or stored.

Integrity (AGENTS.md):

* A list page that fails raises: the site's audit row is ``error`` and the run
  is red. One exception (#1376): a site that is down (its robots.txt answers
  5xx or does not answer, or a list page answers 5xx or does not answer) is
  ``skipped`` with the reason, and the run stays green. A site down for longer
  than ``UNREACHABLE_GRACE_DAYS`` since its last ``ok`` row is ``error`` again,
  so an outage never goes silent. A 4xx list page, a robots.txt that bars us,
  a parse error and the watchdog below stay ``error``. A case page that fails is counted, named in the audit row, and the
  site ends ``error`` with the rows it did land; it is never skipped silently.
* A case page without a CNJ process number yields no case (a key is never
  synthesized); the count is in the audit row.
* Watchdog: a site that lists zero cases after it had cases stored raises. An
  empty list is a broken adapter until shown otherwise. On opted-in sites
  the same applies to a complete loss of document links before any upsert.
* New document links get a HEAD check, at most ``RJ_HEAD_BUDGET`` per site per
  run; ``http_status`` records the answer, and links not checked yet are
  checked on later runs. The link itself always comes from a fetched case page.
* One ``cvm_ingest_log`` row per site per run: entity ``rj``, doc_type the
  site's ``source``.
* A domain in ``sites.KNOWN_DEAD`` gets no request: its row is ``skipped`` with
  the recorded reason (#943). It stays visible, and it is not a failure.
* A site under an ``OUTAGE`` decision in ``sites.DECISIONS`` (#1404) is still tried on
  every run. Still down: ``skipped`` until ``review_by``, then ``error``. Answering
  again: ``error``, nothing written, until a person ends the decision. It never
  logs ``ok``, so a probe cannot restart the grace period.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.fetchers.rj.client import FetchError, PoliteClient, RobotsDisallowed, SiteUnreachable
from src.fetchers.rj.parse import case_blocks, case_links, classify_tipo, parse_case_page
from src.fetchers.rj.sites import BRT, OUTAGE, Decision, Site, collection_plan, dead_source, decision_at
from src.pipeline.ingest_log import Outcome, audited
from src.store.pg_client import get_pg_client, upsert_rows

logger = logging.getLogger(__name__)

ENTITY = "rj"
CONCURRENT_SITES = 8
# A site down on every run is ``skipped`` until its last ``ok`` row is older than this (#1376).
UNREACHABLE_GRACE_DAYS = 7


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw.isdigit() else default


class EmptySiteError(RuntimeError):
    """The site listed no cases although cases from it are stored."""


class MissingDocumentsError(RuntimeError):
    """All document links disappeared from a site that previously listed them."""


class SiteDownTooLongError(RuntimeError):
    """The site has been unreachable since its last ``ok`` row, more than the grace period ago."""


class ReviewOverdueError(RuntimeError):
    """A suspended site is still down after the day its decision had to be reviewed."""


class SuspendedSiteAnswersError(RuntimeError):
    """A suspended site answers again: a person must check it and end the decision."""


def unreachable_reason(exc: BaseException) -> Optional[str]:
    """Why a list-page failure means the site is down, or None when it is a real failure.

    Down: robots.txt answered 5xx or did not answer (``SiteUnreachable``), or the
    list page answered 5xx or did not answer (``FetchError`` with a 5xx, or
    ``unanswered``: a connection, timeout or transport failure). Anything else,
    a 4xx, a redirect loop or a robots.txt that bars us included, is None.
    """
    if isinstance(exc, SiteUnreachable):
        return exc.reason
    if isinstance(exc, FetchError) and (exc.unanswered or (exc.status or 0) >= 500):
        return str(exc)
    return None


@dataclass
class SiteHarvest:
    cases: List[Dict[str, Any]] = field(default_factory=list)
    documents: List[Dict[str, Any]] = field(default_factory=list)
    case_pages: int = 0
    failed_pages: List[str] = field(default_factory=list)
    without_number: List[str] = field(default_factory=list)


def _read_case(out: SiteHarvest, site: Site, html: str, page_url: str, seen_at: datetime) -> None:
    """One case page, or one case block of an inline list page (``page_url`` is that list page)."""
    cp = parse_case_page(html, page_url, site.doc_pattern, site.debtor_xpath, site.debtor_from_title,
                         site.doc_title_xpath)
    if not cp.numero_processo:
        out.without_number.append(page_url)
        return
    out.cases.append({
        "numero_processo": cp.numero_processo,
        "source": site.source,
        "vara": cp.vara,
        "devedor_nome": cp.devedor_nome,
        "aj_name": site.aj_name,
        "aj_case_url": page_url,
        "last_seen_at": seen_at,
    })
    for d in cp.documents:
        out.documents.append({
            "numero_processo": cp.numero_processo,
            "url": d.url,
            "tipo": classify_tipo(d.titulo, d.section),
            "titulo": d.titulo or None,
            "source": site.source,
            "found_on": page_url,
            "last_seen_at": seen_at,
        })


def harvest_site(site: Site, client: PoliteClient, seen_at: datetime) -> SiteHarvest:
    """Read one site. Raises if a list page fails; counts case pages that fail.

    A site with ``inline_blocks_xpath`` has no page per case: each block on the list
    page is read as a case, and the list page is its ``aj_case_url`` and ``found_on``.
    """
    out = SiteHarvest()
    urls: List[str] = []
    for list_url in site.list_urls:
        page = client.get(list_url)  # raises FetchError / RobotsDisallowed
        if site.inline_blocks_xpath:
            for block in case_blocks(page.text, site.inline_blocks_xpath):
                out.case_pages += 1
                _read_case(out, site, block, page.url, seen_at)
            continue
        for u in case_links(page.text, page.url, site.case_pattern, site.case_text,
                          site.case_section, site.case_scope, site.case_card,
                          site.case_anchors_xpath):
            if u not in urls:
                urls.append(u)
    for url in urls:
        try:
            page = client.get(url)
        except (FetchError, RobotsDisallowed) as e:
            out.failed_pages.append(f"{url} ({e})")
            continue
        out.case_pages += 1
        _read_case(out, site, page.text, page.url, seen_at)
    return out


class RJIngestor:
    def __init__(self, pg: Any = None, client_factory=PoliteClient) -> None:
        self._pg = pg or get_pg_client()
        self._client_factory = client_factory
        self._head_budget = _env_int("RJ_HEAD_BUDGET", 300)

    def _stored_cases(self, source: str) -> int:
        with self._pg.cursor() as cur:
            cur.execute("SELECT count(*) FROM rj_case WHERE source = %s", (source,))
            return int(cur.fetchone()[0])

    def _has_stored_documents(self, source: str) -> bool:
        with self._pg.cursor() as cur:
            cur.execute("SELECT 1 FROM rj_document WHERE source = %s LIMIT 1", (source,))
            return cur.fetchone() is not None

    def _last_ok(self, source: str, as_of: datetime) -> Optional[datetime]:
        """When this site last ended ``ok`` in ``cvm_ingest_log``; None if it never did."""
        with self._pg.cursor() as cur:
            cur.execute(
                "SELECT max(finished_at) FROM cvm_ingest_log "
                "WHERE entity = %s AND doc_type = %s AND status = 'ok' AND finished_at <= %s",
                (ENTITY, source, as_of),
            )
            row = cur.fetchone()
            return row[0] if row else None

    def _unchecked_documents(self, source: str, limit: int) -> List[tuple]:
        with self._pg.cursor() as cur:
            cur.execute(
                "SELECT numero_processo, url FROM rj_document "
                "WHERE source = %s AND http_status IS NULL ORDER BY random() LIMIT %s",
                (source, limit),
            )
            return list(cur.fetchall())

    def _check_documents(self, client: PoliteClient, source: str) -> int:
        """HEAD up to the budget of this site's links never checked. Returns links checked.

        Random order: a link that cannot be checked (robots, network) stays
        NULL, and must not hold the head of the queue on every run.
        """
        checked = [(client.status(url), numero, url)
                   for numero, url in self._unchecked_documents(source, self._head_budget)]
        answered = [c for c in checked if c[0] is not None]
        if answered:
            # An UPDATE of existing rows, not an upsert: an INSERT carrying only
            # these columns would fail NOT NULL before ON CONFLICT is considered.
            with self._pg.cursor() as cur:
                cur.executemany(
                    "UPDATE rj_document SET http_status = %s WHERE numero_processo = %s AND url = %s",
                    answered)
        return len(answered)

    def _known_cases(self, source: str, numbers: Sequence[str]) -> int:
        with self._pg.cursor() as cur:
            cur.execute("SELECT count(*) FROM rj_case WHERE source = %s AND numero_processo = ANY(%s)",
                        (source, list(numbers)))
            return int(cur.fetchone()[0])

    def _probe_suspended(self, site: Site, decision: Decision, seen_at: datetime) -> Outcome:
        """Try a site under an ``OUTAGE`` decision. Writes no case and no document."""
        client = self._client_factory()
        try:
            h = harvest_site(site, client, seen_at)
        except (FetchError, RobotsDisallowed) as e:
            reason = unreachable_reason(e)
            if reason is None:
                raise
            if seen_at.astimezone(BRT).date() > decision.review_by:
                raise ReviewOverdueError(
                    f"{site.domain}: site unreachable: {reason}; the decision in {decision.evidence} "
                    f"was due for review by {decision.review_by}") from e
            return Outcome(0, status="skipped", error=(
                f"suspended by {decision.decided_by} on {decision.decided_on}, review by "
                f"{decision.review_by} ({decision.evidence}): {decision.reason}; site unreachable: {reason}"))
        finally:
            client.close()
        numbers = sorted({c["numero_processo"] for c in h.cases})
        raise SuspendedSiteAnswersError(
            f"{site.domain}: answers again: cases={len(numbers)} "
            f"already_stored={self._known_cases(site.source, numbers) if numbers else 0} "
            f"documents={len(h.documents)} failed={len(h.failed_pages)}; nothing written. "
            f"Check who runs the site, then end the decision in {decision.evidence}")

    def _collect_sync(self, site: Site, seen_at: datetime) -> Outcome:
        decision = decision_at(site.domain, seen_at.astimezone(BRT).date())
        if decision is not None:
            if decision.kind == OUTAGE:
                return self._probe_suspended(site, decision, seen_at)
            return Outcome(0, status="skipped", error=decision.reason)
        client = self._client_factory()
        try:
            had = self._stored_cases(site.source)
            try:
                h = harvest_site(site, client, seen_at)
            except (FetchError, RobotsDisallowed) as e:  # a list page: case pages are counted inside
                reason = unreachable_reason(e)
                if reason is None:
                    raise
                return self._skip_unreachable(site, reason, seen_at)
            if not h.cases and had:
                raise EmptySiteError(
                    f"{site.domain}: no case found ({h.case_pages} case pages read, "
                    f"{len(h.failed_pages)} failed) but {had} cases are stored")
            if site.guard_document_loss and not h.documents and self._has_stored_documents(site.source):
                raise MissingDocumentsError(
                    f"{site.domain}: cases={len(h.cases)} documents=0 but prior document links are stored")
            rows = upsert_rows(self._pg, "rj_case", h.cases, conflict_columns="numero_processo,source")
            rows += upsert_rows(self._pg, "rj_document", h.documents, conflict_columns="numero_processo,url")
            checked = self._check_documents(client, site.source)
        finally:
            client.close()
        note = (f"cases={len(h.cases)} documents={len(h.documents)} checked={checked} "
                f"no_number={len(h.without_number)} failed={len(h.failed_pages)}")
        if h.failed_pages:
            return Outcome(rows, status="error", error=f"{note}; first failures: {'; '.join(h.failed_pages[:3])}")
        return Outcome(rows, error=note)

    def _skip_unreachable(self, site: Site, reason: str, seen_at: datetime) -> Outcome:
        """``skipped`` for a site that is down, unless it has been down past the grace period."""
        last_ok = self._last_ok(site.source, seen_at)
        if last_ok is None or seen_at - last_ok > timedelta(days=UNREACHABLE_GRACE_DAYS):
            since = last_ok.isoformat() if last_ok else "never"
            raise SiteDownTooLongError(
                f"{site.domain}: site unreachable: {reason}; last ok run {since}, "
                f"more than {UNREACHABLE_GRACE_DAYS} days ago")
        logger.warning("%s: site unreachable, skipped: %s", site.domain, reason)
        return Outcome(0, status="skipped", error=f"site unreachable: {reason}")

    async def collect(self, sites: Sequence[Site],
                      dead: Optional[Mapping[str, str]] = None, *,
                      seen_at: Optional[datetime] = None) -> Dict[str, int]:
        """Recheck even an old selection against a single run timestamp."""
        if seen_at is None:
            seen_at = datetime.now(timezone.utc)
        if seen_at.utcoffset() is None:
            raise ValueError("seen_at must include a timezone")
        available, excluded = collection_plan(seen_at.astimezone(BRT).date())
        # A caller may still hold yesterday's SITES and KNOWN_DEAD, or pass an
        # adapter directly. Use the names as the selection, never stale reasons.
        selected = {s.domain: s for s in sites}
        requested = set(selected).union(dead or {})
        for site in available:
            if site.domain in requested:
                selected.setdefault(site.domain, site)
        missing = requested - selected.keys() - excluded.keys()
        if missing:
            raise ValueError(f"no adapter or effective decision for {sorted(missing)}")
        sites = [s for s in selected.values() if s.domain not in excluded]
        dead = {d: reason for d, reason in excluded.items() if d in requested}
        gate = asyncio.Semaphore(CONCURRENT_SITES)
        results: Dict[str, int] = {}
        failures: List[str] = []

        for domain, reason in dead.items():
            async def skip(reason: str = reason) -> Outcome:
                return Outcome(0, status="skipped", error=reason)
            results[domain] = await audited(self._pg, ENTITY, dead_source(domain), skip)

        async def one(site: Site) -> None:
            async with gate:
                try:
                    results[site.domain] = await audited(
                        self._pg, ENTITY, site.source,
                        lambda: asyncio.to_thread(self._collect_sync, site, seen_at))
                except Exception as e:  # recorded by audited(); re-raised after every site ran
                    failures.append(f"{site.domain}: {type(e).__name__}: {e}")

        await asyncio.gather(*(one(s) for s in sites))
        if failures:
            raise RuntimeError(f"{len(failures)} of {len(sites)} RJ sites failed: " + " | ".join(failures))
        return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Collect RJ document links from AJ websites (#845).")
    parser.add_argument("--site", action="append", help="inventoried domain; repeatable")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    seen_at = datetime.now(timezone.utc)
    available, excluded = collection_plan(seen_at.astimezone(BRT).date())
    sites = [s for s in available if not args.site or s.domain in args.site]
    dead = {d: r for d, r in excluded.items() if not args.site or d in args.site}
    unknown = set(args.site or ()) - {s.domain for s in sites} - set(dead)
    if unknown:
        parser.error(f"unknown site(s): {sorted(unknown)}")
    results = asyncio.run(RJIngestor().collect(sites, dead, seen_at=seen_at))
    logger.info("RJ collect: %s", results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
