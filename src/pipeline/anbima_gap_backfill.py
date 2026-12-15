"""One-shot back-fill of the indicative-price gap from each bond's chart (#1386).

The 5-session indicative tables (``anbima_debenture_indicative``,
``anbima_cri_cra_indicative``) hold no session from 2026-10-27 to 2026-11-30
for debentures, and from 2026-10-22 to 2026-11-30 for CRI/CRA: nothing
captured them, and the source no longer shows those sessions in its tables.
The 6-month chart on each bond's price page still draws them, as a PU rounded
to 1 decimal with no rate. By owner decision (2026-12-11) that rounded PU goes
into its own table, ``anbima_indicative_gap_pu``, with its capture provenance
and a precision note per row, taken from the parser: a PU the chart sent with
more than 1 decimal is rounded half-up by SILO and says so (#1447). This module never writes the two indicative tables and
never computes a rate.

One chart read per bond. The whole run is one ``cvm_ingest_log`` row
(anbima/indicative_gap_<asset>). A bond whose chart does not load or does not
parse never stops the others, but the run then ends as an error with the rows
that did land and the codes that failed, so a partial run is never read as
complete. A session with no PU in the chart writes no row.

    python -m src.pipeline.anbima_gap_backfill --asset debentures --all-priced
    python -m src.pipeline.anbima_gap_backfill --asset cri_cra --codes 21D0737500
    python -m src.pipeline.anbima_gap_backfill --asset debentures --codes AALM12 --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date
from functools import partial
from typing import Callable, Iterable, Optional

from src.fetchers.anbima_chart_fetcher import AnbimaChartFetcher
from src.fetchers.anbima_debenture_fetcher import BASE_URL, CRI_CRA_BASE_URL
from src.parsers.anbima_chart import parse_chart
from src.parsers.anbima_debenture import AnbimaParseError
from src.pipeline import ingest_log
from src.pipeline.anbima_debenture_pipeline import parse_codes
from src.store.pg_client import get_pg_client, upsert_rows

logger = logging.getLogger(__name__)

TABLE = "anbima_indicative_gap_pu"
KEY = "asset,codigo,data_referencia"
FAILED_CODES_SHOWN = 20


@dataclass(frozen=True)
class Gap:
    base_url: str
    start: date   # first session missing from the 5-session table
    end: date     # last session missing from it


# Measured on 2026-12-10 (#1386): the last session before and the first after
# the gap in each 5-session table.
GAPS = {
    "debentures": Gap(BASE_URL, date(2026, 10, 27), date(2026, 11, 30)),
    "cri_cra": Gap(CRI_CRA_BASE_URL, date(2026, 10, 22), date(2026, 11, 30)),
}


def fetcher_for(asset: str) -> Callable[[], AnbimaChartFetcher]:
    return partial(AnbimaChartFetcher, base_url=GAPS[asset].base_url)


class AnbimaGapBackfill:
    def __init__(self, asset: str, conn=None,
                 fetcher_factory: Optional[Callable[[], AnbimaChartFetcher]] = None):
        if asset not in GAPS:
            raise ValueError(f"unknown asset {asset!r}; expected one of {sorted(GAPS)}")
        self.asset = asset
        self.gap = GAPS[asset]
        self.conn = conn if conn is not None else get_pg_client()
        self.fetcher_factory = fetcher_factory or fetcher_for(asset)

    @property
    def doc_type(self) -> str:
        return f"indicative_gap_{self.asset}"

    async def run(self, codes: Optional[Iterable[str]]) -> int:
        """Back-fill ``codes``; ``None`` reads every code the source prices today."""
        codes = None if codes is None else list(codes)
        capture_id = str(uuid.uuid4())  # the audit run id, never an asset id

        async def work() -> int:
            status: Counter = Counter()
            failed: list[str] = []
            landed = 0
            async with self.fetcher_factory() as fetcher:
                todo = codes if codes is not None else await self._priced(fetcher)

                async def one(code: str) -> None:
                    nonlocal landed
                    s, n = await self._bond(fetcher, capture_id, code)
                    status[s] += 1
                    landed += n
                    if s in ("fetch_error", "parse_error"):
                        failed.append(f"{code} ({s})")
                results = await asyncio.gather(*(one(c) for c in todo), return_exceptions=True)
            # A database error is not a page failure: it ends the run at once.
            errors = [r for r in results if isinstance(r, BaseException)]
            if errors:
                raise ingest_log.PartialIngestError(
                    f"gap back-fill {self.asset}: write failed: {ingest_log.describe(errors[0])}",
                    rows=landed,
                ) from errors[0]
            summary = ", ".join(f"{k}={v}" for k, v in sorted(status.items()))
            logger.info("gap back-fill %s %s: %s, rows=%d", self.asset, capture_id, summary, landed)
            if failed:
                shown = ", ".join(sorted(failed)[:FAILED_CODES_SHOWN])
                more = len(failed) - FAILED_CODES_SHOWN
                raise ingest_log.PartialIngestError(
                    f"gap back-fill {self.asset}: {len(failed)} of {sum(status.values())} bonds failed "
                    f"({summary}): {shown}{f' and {more} more' if more > 0 else ''}",
                    rows=landed,
                )
            return landed

        return await ingest_log.audited(
            self.conn, "anbima", self.doc_type, work, upsert=upsert_rows, run_id=capture_id,
            period_year=self.gap.start.year, period_month=self.gap.start.month,
        )

    async def _priced(self, fetcher) -> list[str]:
        listed = await fetcher.list_codes()
        priced = [x.codigo for x in listed if x.priced]
        logger.info("gap back-fill %s list: %d listed, %d priced", self.asset, len(listed), len(priced))
        if not priced:
            raise AnbimaParseError(f"{self.asset} list: no code shows an indicative PU")
        return priced

    async def _bond(self, fetcher, capture_id: str, code: str) -> tuple[str, int]:
        try:
            cap = await fetcher.fetch_chart(code)
        except Exception as exc:  # noqa: BLE001 — counted as fetch_error, run ends red
            logger.warning("gap back-fill %s %s: %s", self.asset, code, ingest_log.describe(exc))
            return "fetch_error", 0
        try:
            records = parse_chart(cap, self.gap.start, self.gap.end)
        except AnbimaParseError as exc:
            logger.warning("gap back-fill %s %s: %s", self.asset, code, exc)
            return "parse_error", 0
        if not records:
            return "no_data", 0
        for r in records:
            r.update(asset=self.asset, source_url=cap.url,
                     chart_url=cap.chart_url, payload_sha256=cap.sha256,
                     capture_id=capture_id, observed_at=cap.observed_at)
        n = await asyncio.to_thread(upsert_rows, self.conn, TABLE, records, KEY)
        return "parsed", n


async def dry_run(asset: str, codes: list[str]) -> dict:
    """Fetch and parse only: no database, no credentials."""
    gap, out = GAPS[asset], {}
    async with fetcher_for(asset)() as fetcher:
        for code in codes:
            cap = await fetcher.fetch_chart(code)
            rows = parse_chart(cap, gap.start, gap.end)
            out[code] = {"rows": len(rows), "sha256": cap.sha256,
                         "first": str(rows[0]["data_referencia"]) if rows else None,
                         "last": str(rows[-1]["data_referencia"]) if rows else None,
                         "pus": {str(r["data_referencia"]): str(r["pu_indicativo_rounded_brl"]) for r in rows}}
    return out


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--asset", choices=sorted(GAPS), required=True)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--codes", help="Comma-separated codes, e.g. AALM12 or 21D0737500")
    which.add_argument("--all-priced", action="store_true",
                       help="Every code with an indicative PU on the source's search list today")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and parse only, no database")
    args = parser.parse_args(argv)
    codes = None if args.all_priced else parse_codes(args.codes)
    logging.basicConfig(level=logging.INFO)
    if args.dry_run:
        if codes is None:
            raise SystemExit("--dry-run needs --codes")
        print(json.dumps(asyncio.run(dry_run(args.asset, codes)), indent=2))
    else:
        asyncio.run(AnbimaGapBackfill(args.asset).run(codes))


if __name__ == "__main__":
    main()
