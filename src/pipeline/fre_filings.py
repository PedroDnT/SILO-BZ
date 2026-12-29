"""FRE filing index: reconciliation and the as-of rule (#1473).

The index (``cvm_fre_documento``) lists every version of a form. The other
members of the yearly ZIP hold only the newest one. So a question about a past
date must pick the version from the index, then read the member rows of that
exact document version. If there are none, the content is unknown: the newest
version is never used in its place.

Both functions take parsed records (``parse_fre_member``) or rows of the
landing tables. Read the source files of one year, without a database:

    python -m src.pipeline.fre_filings --year 2025
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from src.pipeline import ingest_fre_governance as gov

Group = Tuple[str, date]  # (cnpj_companhia, data_referencia)


def _doc(row: Mapping[str, Any]) -> tuple:
    return tuple(row[c] for c in gov.DOC_KEY)


def _groups(filings: Iterable[Mapping[str, Any]]) -> Dict[Group, List[Mapping[str, Any]]]:
    out: Dict[Group, List[Mapping[str, Any]]] = defaultdict(list)
    for f in filings:
        out[(f["cnpj_companhia"], f["data_referencia"])].append(f)
    return out


def _missing(versions: Iterable[int]) -> List[int]:
    present = set(versions)
    return sorted(set(range(1, max(present) + 1)) - present)


@dataclass(frozen=True)
class AsOf:
    """The form of one company and reference date as known on a cutoff.

    ``filing`` is the highest version with a receipt date on or before the
    cutoff, else None. ``unknown_availability`` (versions with no receipt
    date) and ``missing_versions`` (numbers the index skips) are the ones
    above that version: any of them may have been out by the cutoff, so the
    answer also requires a unique filing at the winning version and receipt
    date. For a tie, keep both IDs and leave the filing unresolved.
    """

    filing: Optional[Mapping[str, Any]]
    unknown_availability: Tuple[int, ...]
    missing_versions: Tuple[int, ...]
    tied_document_ids: Tuple[int, ...] = ()

    @property
    def certain(self) -> bool:
        return not (self.unknown_availability or self.missing_versions or self.tied_document_ids)


def filings_as_of(filings: Iterable[Mapping[str, Any]], cutoff: date) -> Dict[Group, AsOf]:
    """For each company and reference date, the version known on ``cutoff``."""
    out: Dict[Group, AsOf] = {}
    for group, rows in _groups(filings).items():
        known = [r for r in rows if r["data_recebimento"] and r["data_recebimento"] <= cutoff]
        # A later receipt can resolve a repeated version. Numeric IDs cannot
        # establish intraday order or which of two documents corrects the other.
        rank = max(((r["versao"], r["data_recebimento"]) for r in known), default=None)
        finalists = {r["id_documento"]: r for r in known
                     if (r["versao"], r["data_recebimento"]) == rank}
        floor = rank[0] if rank else 0
        out[group] = AsOf(
            next(iter(finalists.values())) if len(finalists) == 1 else None,
            tuple(sorted(r["versao"] for r in rows
                         if not r["data_recebimento"] and r["versao"] >= floor)),
            tuple(v for v in _missing(r["versao"] for r in rows) if v > floor),
            tuple(sorted(finalists)) if len(finalists) > 1 else (),
        )
    return out


def reconcile(
    filings: List[Mapping[str, Any]], members: Mapping[str, Iterable[Mapping[str, Any]]],
) -> Dict[str, Any]:
    """What the index and the members do not agree on. Nothing is repaired.

    ``unjoined``: member documents with no index row of the same document
    version and reference date. ``without_rows``: index filings that the
    member holds no rows for, so their content is not available from it.
    """
    missing = {g: m for g, rows in _groups(filings).items()
               if (m := _missing(r["versao"] for r in rows))}
    repeated = sorted(
        (g, v) for g, rows in _groups(filings).items()
        for v in {r["versao"] for r in rows}
        if sum(r["versao"] == v for r in rows) > 1
    )
    indexed = {_doc(f) + (f["data_referencia"],) for f in filings}
    unjoined: Dict[str, List[tuple]] = {}
    without_rows: Dict[str, List[tuple]] = {}
    for name, rows in members.items():
        docs = {_doc(r) + (r["data_referencia"],) for r in rows}
        unjoined[name] = sorted(docs - indexed)
        without_rows[name] = sorted(indexed - docs)
    return {
        "filings": len(filings),
        "unknown_availability": sorted(_doc(f) for f in filings if not f["data_recebimento"]),
        "missing_versions": missing,
        "repeated_versions": repeated,
        "unjoined": unjoined,
        "without_rows": without_rows,
    }


async def _read(year: int) -> Tuple[gov.Parsed, Dict[str, gov.Parsed]]:
    from src.fetchers.cvm_fetcher import CVMFetcher

    fetcher = CVMFetcher()
    parsed = {}
    for doc_type in ("fre_documento", "fre_auditor", "fre_responsavel"):
        rows = await fetcher.fetch("cia_aberta", doc_type, year)
        parsed[doc_type] = gov.parse_fre_member(gov.MEMBERS[doc_type], rows, f"cia/{doc_type}")
    return parsed.pop("fre_documento"), parsed


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Reconcile one year of the FRE filing index.")
    parser.add_argument("--year", type=int, required=True)
    year = parser.parse_args(argv).year
    index, members = asyncio.run(_read(year))
    report = reconcile(index.records, {k: p.records for k, p in members.items()})
    print(f"{year}: {report['filings']} filings, index rows dropped {dict(index.drops)}")
    print(f"  unknown availability: {len(report['unknown_availability'])}")
    print(f"  company-dates with a missing version: {len(report['missing_versions'])}")
    print(f"  versions filed twice: {len(report['repeated_versions'])}")
    for name, parsed in members.items():
        print(f"  {name}: {len(report['unjoined'][name])} documents not in the index, "
              f"{len(report['without_rows'][name])} filings without rows, "
              f"rows dropped {dict(parsed.drops)}")


if __name__ == "__main__":
    main()
