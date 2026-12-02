"""Rate and indexer of debentures, read from the escritura PDFs filed on IPE (#1228).

    python -m src.pipeline.escritura_debt_terms_pipeline --limit 20 --dry-run
    python -m src.pipeline.escritura_debt_terms_pipeline --protocolo 1283787,1291974
    python -m src.pipeline.escritura_debt_terms_pipeline --cnpj 00001180000126 --force

Reads ``cia_event`` filings in category "Escrituras e aditamentos de debêntures"
(newest first), downloads each ``link_download`` from CVM's RAD, reads the PDF's
text layer (``src/parsers/escritura_debt_terms``; no OCR), sends only the
remuneração / atualização monetária clause windows to the same LangExtract
extractor as the FRE reader (#1212), keeps what ``fre_debt_terms.gate`` accepts on
the whole text and upserts it into ``cia_escritura_debt_terms_extracted``, keyed on
the IPE protocol. Every filing read is recorded in ``cia_escritura_debt_terms_run``
with its status:

* ``read``: the model read its clauses (zero accepted spans is still ``read``);
* ``no_text``: a PDF with no text layer (scanned). Logged and skipped, never guessed;
* ``no_clause``: text but no rate clause found. No model call;
* ``not_pdf``: RAD answered a file that is not a PDF.

A download that fails, is cut short or is an HTML page, or a model call that
fails, is counted and named in the ``cvm_ingest_log`` note, the filing is not
marked read (the next run retries it) and the run ends ``error``.
``--force`` replaces a filing's earlier reading only with a new ``read``; any other
answer keeps the earlier rows and run row. Downloads stay on the RAD host at every
redirect hop. A filing's writes (the forced delete, its spans, its run row) are one
transaction: they land together or not at all.

Cost guards: ``--limit`` (filings, not model calls) and ``--dry-run`` (prints what
would be stored, writes nothing; the model is still called). Needs
``OPENAI_API_KEY``, ``POSTGRES_URL`` and ``requirements-extract.txt``.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from src.parsers import escritura_debt_terms as E
from src.parsers import fre_debt_terms as T
from src.pipeline import ingest_log
from src.pipeline.fre_debt_terms_pipeline import Extractor, langextract_extractor
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

TABLE = "cia_escritura_debt_terms_extracted"
RUN_TABLE = "cia_escritura_debt_terms_run"
CONFLICT = "protocolo,versao,prompt_version,extraction_class,char_start,char_end"
RUN_CONFLICT = "protocolo,versao,prompt_version"
#: The FRE prompt and gates, read over escritura clause windows. A change to the
#: windows (src/parsers/escritura_debt_terms.py) bumps the suffix.
PROMPT_VERSION = f"{T.PROMPT_VERSION}-escritura.1"
#: One filing's write, in one transaction: lock the filing (two runs never write it at
#: once), re-check that no other run recorded it (unless forced), delete its earlier
#: spans under this prompt version, then upsert the new spans and the run row. So a
#: filing always holds exactly one reading.
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(%s || ':' || %s::text))"
DONE_SQL = (f"SELECT 1 FROM {RUN_TABLE} WHERE protocolo = %s AND versao = %s "
            "AND prompt_version = %s")
REPLACE_SQL = f"DELETE FROM {TABLE} WHERE protocolo = %s AND versao = %s AND prompt_version = %s"
RAD_HOST = "www.rad.cvm.gov.br"
DOWNLOAD_ATTEMPTS = 2
MAX_REDIRECTS = 5

PENDING_SQL = """
SELECT e.cd_cvm, e.cnpj_cia, e.protocolo, e.versao, e.assunto, e.link_download
  FROM cia_event e
 WHERE e.categoria = %(categoria)s
   AND e.protocolo IS NOT NULL AND e.versao IS NOT NULL
   AND coalesce(e.link_download, '') <> ''
   AND (%(cnpjs)s::text[] IS NULL OR e.cnpj_cia = ANY(%(cnpjs)s::text[]))
   AND (%(protocolos)s::text[] IS NULL OR e.protocolo = ANY(%(protocolos)s::text[])
        OR substring(e.link_download from '(?i)[?&]numProtocolo=([0-9]+)') = ANY(%(protocolos)s::text[]))
   AND (%(force)s OR NOT EXISTS (
        SELECT 1 FROM cia_escritura_debt_terms_run r
         WHERE r.protocolo = e.protocolo AND r.versao = e.versao
           AND r.prompt_version = %(pv)s))
 ORDER BY e.data_entrega DESC NULLS LAST, e.protocolo, e.versao
 LIMIT %(limit)s
"""

#: url -> (body, content type). Raises on a failed or cut download.
Downloader = Callable[[str], tuple[bytes, str]]


class DownloadError(RuntimeError):
    pass


class OffHost(DownloadError):
    """A link, or a redirect hop, that leaves https on the RAD host. Never retried."""


def _check_rad(url: str) -> None:
    u = urllib.parse.urlparse(url)
    if u.hostname != RAD_HOST or u.scheme != "https":
        raise OffHost(f"not an https RAD link: {u.scheme}://{u.hostname}")


def _upgrade(url: str) -> str:
    """A stored ``http://`` link on the exact RAD host, fetched as ``https://``."""
    u = urllib.parse.urlparse(url)
    if u.scheme == "http" and u.hostname == RAD_HOST and not u.port:
        return urllib.parse.urlunparse(u._replace(scheme="https"))
    return url


def rad_downloader(timeout: float = 120.0, client: Any = None) -> Downloader:
    """GET a RAD link over https only, on CVM's RAD host only, at every redirect hop
    (redirects are followed by hand, at most ``MAX_REDIRECTS``). A stored ``http://``
    RAD link is upgraded to ``https://`` before the fetch; a redirect to http or to
    another host raises ``OffHost``. A non-200,
    an empty body, a body shorter than its Content-Length or an HTML page raises (the
    filing is retried next run). ``client`` is an ``httpx.Client`` (tests pass a mock)."""
    import httpx

    http = client or httpx.Client(timeout=timeout, follow_redirects=False,
                                  headers={"User-Agent": "Mozilla/5.0 (silo-escritura-reader)",
                                           "Accept": "*/*"})

    def fetch(url: str) -> Any:
        for _ in range(MAX_REDIRECTS + 1):
            _check_rad(url)
            r = http.get(url, follow_redirects=False)
            if not r.is_redirect:
                return r
            url = urllib.parse.urljoin(url, r.headers.get("location", ""))
        raise DownloadError(f"more than {MAX_REDIRECTS} redirects")

    def get(url: str) -> tuple[bytes, str]:
        url = _upgrade(url)
        _check_rad(url)
        last: Optional[BaseException] = None
        for attempt in range(DOWNLOAD_ATTEMPTS):
            try:
                r = fetch(url)
                body = r.content
                if r.status_code != 200 or not body:
                    raise DownloadError(f"HTTP {r.status_code}, {len(body)} bytes")
                expected = r.headers.get("content-length")
                # bytes on the wire, before any decompression (a body not streamed: its length)
                got = r.num_bytes_downloaded or len(body)
                if expected and expected.isdigit() and int(expected) != got:
                    raise DownloadError(f"cut download: {got} of {expected} bytes")
                ctype = r.headers.get("content-type", "")
                if "html" in ctype.lower() or body[:512].lstrip().lower().startswith((b"<!doctype", b"<html")):
                    raise DownloadError("RAD answered an HTML page")
                return body, ctype
            except (httpx.HTTPError, DownloadError) as exc:
                if isinstance(exc, OffHost):
                    raise
                last = exc
                if attempt + 1 < DOWNLOAD_ATTEMPTS:
                    time.sleep(3)
        raise DownloadError(ingest_log.describe(last)) from last

    return get


class EscrituraDebtTermsExtractor:
    def __init__(self, conn=None, extractor: Optional[Extractor] = None,
                 downloader: Optional[Downloader] = None, model_id: str = T.DEFAULT_MODEL) -> None:
        self.conn = conn if conn is not None else get_pg_client()
        self.model_id = model_id
        self._extractor = extractor
        self._downloader = downloader
        self.last_outcome: Optional[ingest_log.Outcome] = None

    def _rows(self, limit: Optional[int], cnpj: Optional[str], protocolo: Optional[str],
              force: bool) -> list[tuple]:
        def split(v: Optional[str]) -> Optional[list[str]]:
            return [x.strip() for x in v.split(",") if x.strip()] or None if v else None

        with self.conn.cursor() as cur:
            cur.execute(PENDING_SQL, {"categoria": E.CATEGORY, "cnpjs": split(cnpj),
                                      "protocolos": split(protocolo), "force": force,
                                      "pv": PROMPT_VERSION, "limit": limit})
            return cur.fetchall()

    def run(self, limit: Optional[int] = None, cnpj: Optional[str] = None,
            protocolo: Optional[str] = None, force: bool = False,
            dry_run: bool = False) -> ingest_log.Outcome:
        extractor = self._extractor or langextract_extractor(self.model_id)
        download = self._downloader or rad_downloader()
        rows = self._rows(limit, cnpj, protocolo, force)
        stored = replaced = 0
        status_count: dict[str, int] = {}
        dropped: dict[str, int] = {}
        failed: list[str] = []
        truncated = kept = raced = 0
        for cd_cvm, cnpj_cia, proto, versao, assunto, link in rows:
            tag = f"{proto}v{versao}"
            keys = {"cd_cvm": cd_cvm, "cnpj_cia": cnpj_cia, "protocolo": proto, "versao": versao,
                    "emissao": E.emissao_from_assunto(assunto)}
            run_row: dict[str, Any] = {**keys, "prompt_version": PROMPT_VERSION, "model_id": self.model_id,
                                       "pages": None, "text_chars": None, "text_sha256": None,
                                       "clause_chars": 0, "proposed": 0, "accepted": 0, "dropped": "{}"}
            out: list[dict] = []
            try:
                body, ctype = download(link)
                try:
                    text, pages = E.pdf_text(body)
                except E.NotPdf:
                    status = "not_pdf"
                    logger.warning("%s: RAD answered %s, not a PDF; skipped", tag, ctype or "no content type")
                else:
                    run_row.update(pages=pages, text_chars=len(text),
                                   text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
                    windows, cut = E.clause_windows(text)
                    # A short text that still holds a rate clause is read: "no text" is
                    # only a PDF with neither a text layer nor a clause.
                    if not windows and not E.has_text(text):
                        status = "no_text"
                        logger.warning("%s: PDF has no text layer (%d pages); skipped, no OCR", tag, pages)
                    elif not windows:
                        status = "no_clause"
                    else:
                        status = "read"
                        truncated += cut
                        proposals: list[T.Proposal] = []
                        for a, b in windows:
                            for p in extractor(text[a:b]):
                                proposals.append(T.Proposal(
                                    p.cls, None if p.start is None else p.start + a,
                                    None if p.end is None else p.end + a, p.attributes))
                        g = T.gate(text, proposals)
                        for k, v in g.dropped.items():
                            dropped[k] = dropped.get(k, 0) + v
                        run_row.update(clause_chars=sum(b - a for a, b in windows), proposed=len(proposals),
                                       accepted=len(g.rows), dropped=json.dumps(g.dropped, sort_keys=True))
                        out = g.rows
            except Exception as exc:  # noqa: BLE001 — counted, named in the log note, run ends error
                logger.warning("%s: %s", tag, ingest_log.describe(exc))
                failed.append(f"{tag}:{ingest_log.describe(exc)[:80]}")
                continue
            status_count[status] = status_count.get(status, 0) + 1
            now = datetime.now(timezone.utc)
            run_row.update(status=status, extracted_at=now)
            data = [{**keys, **r, "model_id": self.model_id, "prompt_version": PROMPT_VERSION,
                     "extracted_at": now} for r in out]
            if dry_run:
                print(json.dumps({"protocolo": proto, "versao": versao, "status": status,
                                  "emissao": keys["emissao"], "accepted": out,
                                  "dropped": json.loads(run_row["dropped"])},
                                 default=str, ensure_ascii=False))
                continue
            if force and status != "read":
                # A forced reread replaces only with a reading: a not_pdf / no_text /
                # no_clause answer keeps the earlier rows and run row as they were.
                kept += 1
                logger.warning("%s: forced reread got %s; earlier reading kept", tag, status)
                continue
            n = gone = 0
            with transaction(self.conn) as cur:
                cur.execute(LOCK_SQL, (proto, versao))
                done = False
                if not force:
                    cur.execute(DONE_SQL, (proto, versao, PROMPT_VERSION))
                    done = cur.fetchone() is not None
                if done:
                    raced += 1
                    logger.warning("%s: another run recorded it first; its reading kept", tag)
                else:
                    cur.execute(REPLACE_SQL, (proto, versao, PROMPT_VERSION))
                    gone = max(cur.rowcount or 0, 0)
                    n = execute_upsert(cur, TABLE, data, conflict_columns=CONFLICT)
                    execute_upsert(cur, RUN_TABLE, [run_row], conflict_columns=RUN_CONFLICT)
            stored += n
            replaced += gone
        note = (f"read {len(rows)} filings {json.dumps(status_count, sort_keys=True)}, stored {stored} "
                f"extractions, model {self.model_id}, prompt v{PROMPT_VERSION}, clause cap hit {truncated}, "
                f"replaced {replaced}, force kept {kept}, read by another run {raced}, dropped {json.dumps(dropped, sort_keys=True)}")
        if not rows and (cnpj or protocolo):
            return ingest_log.Outcome(0, "error", f"{note}; the --cnpj/--protocolo filter selected no "
                                      "pending filing (no match, or already read under this prompt version)")
        if failed:
            return ingest_log.Outcome(stored, "error",
                                      f"{note}; {len(failed)} filings failed: {'; '.join(failed[:10])}")
        return ingest_log.Outcome(stored, "ok", note)

    async def ingest(self, **kw: Any) -> int:
        async def work() -> ingest_log.Outcome:
            self.last_outcome = await asyncio.to_thread(self.run, **kw)
            return self.last_outcome

        return await ingest_log.audited(self.conn, "cia_aberta", "escritura_debt_terms", work,
                                        upsert=upsert_rows)


def main(argv: Optional[list[str]] = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=None, help="At most this many filings")
    p.add_argument("--cnpj", default=None, help="One company or a comma-separated list (14 digits each)")
    p.add_argument("--protocolo", default=None, help="IPE protocols, comma-separated: the numProtocolo of the RAD link "
                   "(e.g. 1283787) or the full cia_event.protocolo")
    p.add_argument("--force", action="store_true", help="Re-read filings already done under this prompt version")
    p.add_argument("--dry-run", action="store_true", help="Print what would be stored; write nothing")
    p.add_argument("--model", default=os.environ.get("FRE_TERMS_MODEL", T.DEFAULT_MODEL))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    ex = EscrituraDebtTermsExtractor(model_id=args.model)
    kw = dict(limit=args.limit, cnpj=args.cnpj, protocolo=args.protocolo, force=args.force,
              dry_run=args.dry_run)
    if args.dry_run:
        out = ex.run(**kw)
    else:
        asyncio.run(ex.ingest(**kw))
        out = ex.last_outcome
    print(out.error)
    if out.status == "error":
        raise SystemExit("escritura_debt_terms ended error (see cvm_ingest_log)")


if __name__ == "__main__":
    main()
