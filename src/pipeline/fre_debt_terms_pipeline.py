"""Rate and indexer of FRE debentures, extracted from free text (#1212).

    python -m src.pipeline.fre_debt_terms_pipeline                 # every pending row
    python -m src.pipeline.fre_debt_terms_pipeline --limit 20 --dry-run
    python -m src.pipeline.fre_debt_terms_pipeline --cnpj 02558115000121,61695227000193 --force

Reads ``cvm_fre_outro_valor_mobiliario`` (debentures, the newest FRE version of
each company), sends ``caracteristicas_divida`` to a language model through
LangExtract, keeps only what ``src/parsers/fre_debt_terms.gate`` accepts and
upserts it into ``cvm_fre_debt_terms_extracted``. Every source row it read is
recorded in ``cvm_fre_debt_terms_run`` (model, prompt version, counts), so a
rerun skips rows already done under the same prompt version and a row whose text
states no rate is still known to have been read.

The rows are model readings of company text, not CVM fields: every row carries
its source span and offsets, the model and the prompt version. Internal only: no
client grant, no API resource.

Needs ``OPENAI_API_KEY`` (and ``POSTGRES_URL``) and ``requirements-extract.txt``.
A row whose model call fails is counted and named in the ``cvm_ingest_log`` note,
and the run ends ``error``; the other rows are kept.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from src.parsers import fre_debt_terms as T
from src.pipeline import ingest_log
from src.store.pg_client import get_pg_client, upsert_rows

logger = logging.getLogger(__name__)

TABLE = "cvm_fre_debt_terms_extracted"
RUN_TABLE = "cvm_fre_debt_terms_run"
CONFLICT = "id_documento,row_hash,prompt_version,extraction_class,char_start,char_end"
RUN_CONFLICT = "id_documento,row_hash,prompt_version"
#: A forced reread replaces the row's earlier reading under the same prompt version,
#: so a span the model no longer proposes does not stay behind. It runs AFTER the new
#: rows are stored (each statement commits on its own): it removes only rows the
#: reread did not write, so a failed upsert leaves the earlier reading in place.
REPLACE_SQL = (f"DELETE FROM {TABLE} WHERE id_documento = %s AND row_hash = %s "
               "AND prompt_version = %s AND extracted_at < %s")
MIN_TEXT = 10

#: The newest FRE version of each company, debenture rows only, not yet read under
#: this prompt version (unless forced).
PENDING_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (cnpj_cia) cnpj_cia, data_refer, versao
      FROM cvm_fre_outro_valor_mobiliario
     ORDER BY cnpj_cia, data_refer DESC, versao DESC
)
SELECT o.cnpj_cia, o.data_refer, o.versao, o.id_documento, o.row_hash, o.caracteristicas_divida
  FROM cvm_fre_outro_valor_mobiliario o
  JOIN latest l USING (cnpj_cia, data_refer, versao)
 WHERE o.valor_mobiliario ILIKE 'deb%%'
   AND length(btrim(coalesce(o.caracteristicas_divida, ''))) >= %(min_text)s
   AND (%(cnpjs)s::text[] IS NULL OR o.cnpj_cia = ANY(%(cnpjs)s::text[]))
   AND (%(force)s OR NOT EXISTS (
        SELECT 1 FROM cvm_fre_debt_terms_run r
         WHERE r.id_documento = o.id_documento AND r.row_hash = o.row_hash
           AND r.prompt_version = %(pv)s))
 ORDER BY o.cnpj_cia, o.id_documento, o.row_hash
 LIMIT %(limit)s
"""

Extractor = Callable[[str], list[T.Proposal]]


def langextract_extractor(model_id: str, api_key: Optional[str] = None) -> Extractor:
    """The model call, isolated so tests replace it. Imports langextract lazily."""
    import langextract as lx  # requirements-extract.txt

    key = api_key or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    examples = [
        lx.data.ExampleData(text=text, extractions=[
            lx.data.Extraction(cls, span, attributes=attrs) for cls, span, attrs in ext])
        for text, ext in T.EXAMPLES
    ]

    def extract(text: str) -> list[T.Proposal]:
        res = lx.extract(
            text_or_documents=text, prompt_description=T.PROMPT, examples=examples,
            model_id=model_id, api_key=key, fence_output=True, use_schema_constraints=False,
            max_char_buffer=3000, show_progress=False,
        )
        out = []
        for e in res.extractions or []:
            ci = e.char_interval
            out.append(T.Proposal(e.extraction_class, ci.start_pos if ci else None,
                                  ci.end_pos if ci else None, dict(e.attributes or {})))
        return out

    return extract


class FreDebtTermsExtractor:
    def __init__(self, conn=None, extractor: Optional[Extractor] = None,
                 model_id: str = T.DEFAULT_MODEL) -> None:
        self.conn = conn if conn is not None else get_pg_client()
        self.model_id = model_id
        self._extractor = extractor
        self.last_outcome: Optional[ingest_log.Outcome] = None

    def _rows(self, limit: Optional[int], cnpj: Optional[str], force: bool) -> list[tuple]:
        with self.conn.cursor() as cur:
            cnpjs = [c.strip() for c in cnpj.split(",") if c.strip()] if cnpj else None
            cur.execute(PENDING_SQL, {"min_text": MIN_TEXT, "cnpjs": cnpjs, "force": force,
                                      "pv": T.PROMPT_VERSION, "limit": limit})
            return cur.fetchall()

    def run(self, limit: Optional[int] = None, cnpj: Optional[str] = None, force: bool = False,
            dry_run: bool = False) -> ingest_log.Outcome:
        extractor = self._extractor or langextract_extractor(self.model_id)
        rows = self._rows(limit, cnpj, force)
        stored = 0
        replaced = 0
        failed: list[str] = []
        dropped: dict[str, int] = {}
        for cnpj_cia, data_refer, versao, id_doc, row_hash, text in rows:
            try:
                proposals = extractor(text)
            except Exception as exc:  # noqa: BLE001 — counted, named in the log note, run ends error
                logger.warning("%s %s: model call failed (%s)", cnpj_cia, id_doc, ingest_log.describe(exc))
                failed.append(f"{id_doc}:{ingest_log.describe(exc)[:80]}")
                continue
            g = T.gate(text, proposals)
            for k, v in g.dropped.items():
                dropped[k] = dropped.get(k, 0) + v
            now = datetime.now(timezone.utc)
            keys = {"cnpj_cia": cnpj_cia, "data_refer": data_refer, "versao": versao,
                    "id_documento": id_doc, "row_hash": row_hash}
            out = [{**keys, **r, "model_id": self.model_id, "prompt_version": T.PROMPT_VERSION,
                    "extracted_at": now} for r in g.rows]
            run_row = {**keys, "prompt_version": T.PROMPT_VERSION, "model_id": self.model_id,
                       "proposed": len(proposals), "accepted": len(g.rows),
                       "dropped": json.dumps(g.dropped, sort_keys=True), "extracted_at": now}
            if dry_run:
                print(json.dumps({"row": id_doc, "cnpj": cnpj_cia, "accepted": g.rows,
                                  "dropped": g.dropped}, default=str, ensure_ascii=False))
                continue
            if out:
                stored += upsert_rows(self.conn, TABLE, out, conflict_columns=CONFLICT)
            if force:
                with self.conn.cursor() as cur:
                    cur.execute(REPLACE_SQL, (id_doc, row_hash, T.PROMPT_VERSION, now))
                    replaced += max(cur.rowcount or 0, 0)
            upsert_rows(self.conn, RUN_TABLE, [run_row], conflict_columns=RUN_CONFLICT)
        note = (f"read {len(rows)} rows, stored {stored} extractions, model {self.model_id}, "
                f"prompt v{T.PROMPT_VERSION}, replaced {replaced}, dropped {json.dumps(dropped, sort_keys=True)}")
        if failed:
            return ingest_log.Outcome(stored, "error",
                                      f"{note}; {len(failed)} model calls failed: {'; '.join(failed[:10])}")
        return ingest_log.Outcome(stored, "ok", note)

    async def ingest(self, **kw: Any) -> int:
        async def work() -> ingest_log.Outcome:
            self.last_outcome = await asyncio.to_thread(self.run, **kw)
            return self.last_outcome

        return await ingest_log.audited(self.conn, "cia_aberta", "fre_debt_terms", work, upsert=upsert_rows)


def main(argv: Optional[list[str]] = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=None, help="At most this many source rows")
    p.add_argument("--cnpj", default=None, help="One company or a comma-separated list (14 digits each)")
    p.add_argument("--force", action="store_true", help="Re-read rows already done under this prompt version")
    p.add_argument("--dry-run", action="store_true", help="Print what would be stored; write nothing")
    p.add_argument("--model", default=os.environ.get("FRE_TERMS_MODEL", T.DEFAULT_MODEL))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    ex = FreDebtTermsExtractor(model_id=args.model)
    kw = dict(limit=args.limit, cnpj=args.cnpj, force=args.force, dry_run=args.dry_run)
    if args.dry_run:
        ex.run(**kw)
        return
    asyncio.run(ex.ingest(**kw))
    out = ex.last_outcome
    print(out.error)
    if out.status == "error":
        raise SystemExit("fre_debt_terms ended error (see cvm_ingest_log)")


if __name__ == "__main__":
    main()
