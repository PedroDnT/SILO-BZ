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

A row's writes (the forced delete, its spans, its run row) happen inside one
transaction guarded by an advisory lock: they land together or not at all.

Needs ``OPENAI_API_KEY`` (and ``POSTGRES_URL``) and ``requirements-extract.txt``.
A row whose model call fails is counted and named in the ``cvm_ingest_log`` note,
and the run ends ``error``; the other rows are kept.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime
from typing import Any, Optional

from src.parsers import fre_debt_terms as T
from src.pipeline import ingest_log
from src.pipeline.debt_terms_runner import (
    DebtTermsRunner,
    ExtractedItem,
    ExtractionSpec,
    Extractor,
    langextract_extractor,
    run_cli,
    split_csv_arg,
)
from src.store.pg_client import execute_upsert, get_pg_client, transaction, upsert_rows

logger = logging.getLogger(__name__)

TABLE = "cvm_fre_debt_terms_extracted"
RUN_TABLE = "cvm_fre_debt_terms_run"
CONFLICT = "id_documento,row_hash,prompt_version,extraction_class,char_start,char_end"
RUN_CONFLICT = "id_documento,row_hash,prompt_version"
#: One row's write, in one transaction: lock the row (two runs never write it at
#: once), re-check that no other run recorded it (unless forced), delete its earlier
#: spans under this prompt version, then upsert the new spans and the run row.
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('fre:' || %s || ':' || %s))"
DONE_SQL = (
    f"SELECT 1 FROM {RUN_TABLE} WHERE id_documento = %s AND row_hash = %s "
    "AND prompt_version = %s"
)
REPLACE_SQL = f"DELETE FROM {TABLE} WHERE id_documento = %s AND row_hash = %s AND prompt_version = %s"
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

SPEC = ExtractionSpec(
    entity="cia_aberta",
    doc_type="fre_debt_terms",
    table=TABLE,
    run_table=RUN_TABLE,
    conflict=CONFLICT,
    run_conflict=RUN_CONFLICT,
    prompt_version=T.PROMPT_VERSION,
    lock_sql=LOCK_SQL,
    done_sql=DONE_SQL,
    replace_sql=REPLACE_SQL,
    item_noun="row",
    failure_noun="model calls",
    filter_label="--cnpj",
)

__all__ = [
    "CONFLICT",
    "DONE_SQL",
    "Extractor",
    "FreDebtTermsExtractor",
    "LOCK_SQL",
    "MIN_TEXT",
    "PENDING_SQL",
    "REPLACE_SQL",
    "RUN_CONFLICT",
    "RUN_TABLE",
    "SPEC",
    "TABLE",
    "langextract_extractor",
    "main",
]


class FreDebtTermsExtractor:
    def __init__(
        self,
        conn: Any = None,
        extractor: Optional[Extractor] = None,
        model_id: str = T.DEFAULT_MODEL,
    ) -> None:
        self._runner = DebtTermsRunner(
            SPEC,
            conn=conn if conn is not None else get_pg_client(),
            extractor=extractor,
            model_id=model_id,
        )
        self.conn = self._runner.conn
        self.model_id = model_id
        self._extractor = extractor

    @property
    def last_outcome(self) -> Optional[ingest_log.Outcome]:
        return self._runner.last_outcome

    @last_outcome.setter
    def last_outcome(self, value: Optional[ingest_log.Outcome]) -> None:
        self._runner.last_outcome = value

    def _rows(self, limit: Optional[int], cnpj: Optional[str], force: bool) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(
                PENDING_SQL,
                {
                    "min_text": MIN_TEXT,
                    "cnpjs": split_csv_arg(cnpj),
                    "force": force,
                    "pv": T.PROMPT_VERSION,
                    "limit": limit,
                },
            )
            return cur.fetchall()

    def run(
        self,
        limit: Optional[int] = None,
        cnpj: Optional[str] = None,
        force: bool = False,
        dry_run: bool = False,
    ) -> ingest_log.Outcome:
        rows = self._rows(limit, cnpj, force)

        def process_row(row: tuple, ext: Extractor, now: datetime) -> ExtractedItem:
            cnpj_cia, data_refer, versao, id_doc, row_hash, text = row
            proposals = ext(text)
            g = T.gate(text, proposals)
            keys = {
                "cnpj_cia": cnpj_cia,
                "data_refer": data_refer,
                "versao": versao,
                "id_documento": id_doc,
                "row_hash": row_hash,
            }
            out = [
                {
                    **keys,
                    **r,
                    "model_id": self.model_id,
                    "prompt_version": T.PROMPT_VERSION,
                    "extracted_at": now,
                }
                for r in g.rows
            ]
            run_row = {
                **keys,
                "prompt_version": T.PROMPT_VERSION,
                "model_id": self.model_id,
                "proposed": len(proposals),
                "accepted": len(g.rows),
                "dropped": json.dumps(g.dropped, sort_keys=True),
                "extracted_at": now,
            }
            return ExtractedItem(
                tag=str(id_doc),
                lock_params=(id_doc, row_hash),
                done_params=(id_doc, row_hash, T.PROMPT_VERSION),
                replace_params=(id_doc, row_hash, T.PROMPT_VERSION),
                data_rows=out,
                run_row=run_row,
                dropped=dict(g.dropped),
                dry_run_payload={
                    "row": id_doc,
                    "cnpj": cnpj_cia,
                    "accepted": g.rows,
                    "dropped": g.dropped,
                },
            )

        return self._runner.execute_run(
            rows,
            process_row,
            tag_for_row=lambda r: str(r[3]),
            force=force,
            dry_run=dry_run,
            filter_active=bool(cnpj),
            execute_upsert_fn=execute_upsert,
            transaction_fn=transaction,
        )

    async def ingest(self, **kw: Any) -> int:
        return await self._runner.ingest_audited(lambda: self.run(**kw), upsert_fn=upsert_rows)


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
    run_cli(
        ex,
        doc_type=SPEC.doc_type,
        dry_run=args.dry_run,
        limit=args.limit,
        cnpj=args.cnpj,
        force=args.force,
    )


if __name__ == "__main__":
    main()
