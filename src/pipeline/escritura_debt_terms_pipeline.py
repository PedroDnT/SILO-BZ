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
import hashlib
import json
import logging
import os
from datetime import datetime
from typing import Any, Optional

from src.fetchers.rad_fetcher import (
    DOWNLOAD_ATTEMPTS,
    MAX_REDIRECTS,
    RAD_HOST,
    DownloadError,
    Downloader,
    OffHost,
    rad_downloader,
)
from src.parsers import escritura_debt_terms as E
from src.parsers import fre_debt_terms as T
from src.pipeline import ingest_log
from src.pipeline.debt_terms_runner import (
    DebtTermsRunner,
    ExtractedItem,
    ExtractionSpec,
    Extractor,
    RunStats,
    langextract_extractor,
    run_cli,
    split_csv_arg,
)
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

TABLE = "cia_escritura_debt_terms_extracted"
RUN_TABLE = "cia_escritura_debt_terms_run"
CONFLICT = "protocolo,versao,prompt_version,extraction_class,char_start,char_end"
RUN_CONFLICT = "protocolo,versao,prompt_version"
#: The FRE prompt and gates, read over escritura clause windows. Bump the suffix
#: when window selection or escritura-specific gating changes a stored reading.
PROMPT_VERSION = f"{T.PROMPT_VERSION}-escritura.2"
#: One filing's write, in one transaction: lock the filing (two runs never write it at
#: once), re-check that no other run recorded it (unless forced), delete its earlier
#: spans under this prompt version, then upsert the new spans and the run row. A
#: filing holds one reading per prompt version.
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(%s || ':' || %s::text))"
DONE_SQL = (
    f"SELECT 1 FROM {RUN_TABLE} WHERE protocolo = %s AND versao = %s "
    "AND prompt_version = %s"
)
REPLACE_SQL = f"DELETE FROM {TABLE} WHERE protocolo = %s AND versao = %s AND prompt_version = %s"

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

SPEC = ExtractionSpec(
    entity="cia_aberta",
    doc_type="escritura_debt_terms",
    table=TABLE,
    run_table=RUN_TABLE,
    conflict=CONFLICT,
    run_conflict=RUN_CONFLICT,
    prompt_version=PROMPT_VERSION,
    lock_sql=LOCK_SQL,
    done_sql=DONE_SQL,
    replace_sql=REPLACE_SQL,
    item_noun="filing",
    failure_noun="filings",
    filter_label="--cnpj/--protocolo",
)

__all__ = [
    "CONFLICT",
    "DONE_SQL",
    "DOWNLOAD_ATTEMPTS",
    "DownloadError",
    "Downloader",
    "EscrituraDebtTermsExtractor",
    "Extractor",
    "LOCK_SQL",
    "MAX_REDIRECTS",
    "OffHost",
    "PENDING_SQL",
    "PROMPT_VERSION",
    "RAD_HOST",
    "REPLACE_SQL",
    "RUN_CONFLICT",
    "RUN_TABLE",
    "SPEC",
    "TABLE",
    "langextract_extractor",
    "main",
    "rad_downloader",
]


def _format_note(stats: RunStats) -> str:
    truncated = stats.extra_counters.get("truncated", 0)
    return (
        f"read {stats.total_rows} filings {json.dumps(stats.status_count, sort_keys=True)}, "
        f"stored {stats.stored} extractions, model {stats.model_id}, prompt v{stats.prompt_version}, "
        f"clause cap hit {truncated}, replaced {stats.replaced}, force kept {stats.kept}, "
        f"read by another run {stats.raced}, dropped {json.dumps(stats.dropped, sort_keys=True)}"
    )


class EscrituraDebtTermsExtractor:
    def __init__(
        self,
        conn: Any = None,
        extractor: Optional[Extractor] = None,
        downloader: Optional[Downloader] = None,
        model_id: str = T.DEFAULT_MODEL,
    ) -> None:
        self._runner = DebtTermsRunner(
            SPEC,
            conn=conn if conn is not None else get_pg_client(),
            extractor=extractor,
            downloader=downloader,
            model_id=model_id,
            format_note=_format_note,
        )
        self.conn = self._runner.conn
        self.model_id = model_id
        self._extractor = extractor
        self._downloader = downloader

    @property
    def last_outcome(self) -> Optional[ingest_log.Outcome]:
        return self._runner.last_outcome

    @last_outcome.setter
    def last_outcome(self, value: Optional[ingest_log.Outcome]) -> None:
        self._runner.last_outcome = value

    def _rows(
        self,
        limit: Optional[int],
        cnpjs: Optional[list[str]],
        protocolos: Optional[list[str]],
        force: bool,
    ) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(
                PENDING_SQL,
                {
                    "categoria": E.CATEGORY,
                    "cnpjs": cnpjs,
                    "protocolos": protocolos,
                    "force": force,
                    "pv": PROMPT_VERSION,
                    "limit": limit,
                },
            )
            return cur.fetchall()

    def run(
        self,
        limit: Optional[int] = None,
        cnpj: Optional[str] = None,
        protocolo: Optional[str] = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> ingest_log.Outcome:
        cnpjs = split_csv_arg(cnpj)
        protocolos = split_csv_arg(protocolo)
        if cnpj is not None and cnpjs is None:
            return ingest_log.Outcome(0, "error", "--cnpj must contain at least one CNPJ")
        if protocolo is not None and protocolos is None:
            return ingest_log.Outcome(0, "error", "--protocolo must contain at least one protocol")
        extractor = self._runner.resolve_extractor()
        download = self._runner.resolve_downloader(rad_downloader)
        rows = self._rows(limit, cnpjs, protocolos, force)

        def process_row(row: tuple, ext: Extractor, now: datetime) -> ExtractedItem:
            cd_cvm, cnpj_cia, proto, versao, assunto, link = row
            tag = f"{proto}v{versao}"
            keys = {
                "cd_cvm": cd_cvm,
                "cnpj_cia": cnpj_cia,
                "protocolo": proto,
                "versao": versao,
                "emissao": E.emissao_from_assunto(assunto),
            }
            run_row: dict[str, Any] = {
                **keys,
                "prompt_version": PROMPT_VERSION,
                "model_id": self.model_id,
                "pages": None,
                "text_chars": None,
                "text_sha256": None,
                "clause_chars": 0,
                "proposed": 0,
                "accepted": 0,
                "dropped": "{}",
            }
            out: list[dict[str, Any]] = []
            row_dropped: dict[str, int] = {}
            extra: dict[str, int] = {}

            body, ctype = download(link)
            try:
                text, pages = E.pdf_text(body)
            except E.NotPdf:
                status = "not_pdf"
                logger.warning("%s: RAD answered %s, not a PDF; skipped", tag, ctype or "no content type")
            else:
                run_row.update(
                    pages=pages,
                    text_chars=len(text),
                    text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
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
                    if cut:
                        extra["truncated"] = int(cut)
                    proposals: list[T.Proposal] = []
                    for a, b in windows:
                        for p in ext(text[a:b]):
                            proposals.append(
                                T.Proposal(
                                    p.cls,
                                    None if p.start is None else p.start + a,
                                    None if p.end is None else p.end + a,
                                    p.attributes,
                                    window_start=a,
                                )
                            )
                    g = T.gate(text, proposals)
                    row_dropped = dict(g.dropped)
                    run_row.update(
                        clause_chars=sum(b - a for a, b in windows),
                        proposed=len(proposals),
                        accepted=len(g.rows),
                        dropped=json.dumps(g.dropped, sort_keys=True),
                    )
                    out = g.rows

            run_row.update(status=status, extracted_at=now)
            data = [
                {
                    **keys,
                    **r,
                    "model_id": self.model_id,
                    "prompt_version": PROMPT_VERSION,
                    "extracted_at": now,
                }
                for r in out
            ]
            return ExtractedItem(
                tag=tag,
                lock_params=(proto, versao),
                done_params=(proto, versao, PROMPT_VERSION),
                replace_params=(proto, versao, PROMPT_VERSION),
                data_rows=data,
                run_row=run_row,
                dropped=row_dropped,
                dry_run_payload={
                    "protocolo": proto,
                    "versao": versao,
                    "status": status,
                    "emissao": keys["emissao"],
                    "accepted": out,
                    "dropped": json.loads(run_row["dropped"]),
                },
                status=status,
                # A forced reread replaces only with a reading: a not_pdf / no_text /
                # no_clause answer keeps the earlier rows and run row as they were.
                allow_force_replace=(status == "read"),
                extra_counters=extra,
            )

        return self._runner.execute_run(
            rows,
            process_row,
            tag_for_row=lambda r: f"{r[2]}v{r[3]}",
            force=force,
            dry_run=dry_run,
            filter_active=bool(cnpjs or protocolos),
            execute_upsert_fn=execute_upsert,
            transaction_fn=transaction,
            extractor=extractor,
        )

    async def ingest(self, **kw: Any) -> int:
        return await self._runner.ingest_audited(lambda: self.run(**kw), upsert_fn=upsert_rows)


def main(argv: Optional[list[str]] = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=None, help="At most this many filings")
    p.add_argument("--cnpj", default=None, help="One company or a comma-separated list (14 digits each)")
    p.add_argument(
        "--protocolo",
        default=None,
        help="IPE protocols, comma-separated: the numProtocolo of the RAD link "
        "(e.g. 1283787) or the full cia_event.protocolo",
    )
    p.add_argument("--force", action="store_true", help="Re-read filings already done under this prompt version")
    p.add_argument("--dry-run", action="store_true", help="Print what would be stored; write nothing")
    p.add_argument("--model", default=os.environ.get("FRE_TERMS_MODEL", T.DEFAULT_MODEL))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    ex = EscrituraDebtTermsExtractor(model_id=args.model)
    run_cli(
        ex,
        doc_type=SPEC.doc_type,
        dry_run=args.dry_run,
        limit=args.limit,
        cnpj=args.cnpj,
        protocolo=args.protocolo,
        force=args.force,
    )


if __name__ == "__main__":
    main()
