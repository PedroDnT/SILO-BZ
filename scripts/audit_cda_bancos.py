"""Inspect one local monthly ZIP. Run with python -m scripts.audit_cda_bancos."""

import argparse
import hashlib
import json
import zipfile
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from src.fetchers.cvm_config import DatasetConfig
from src.parsers.fi_cda_bancos import PARSER_VERSION, positions


def audit(path: Path, period: date) -> dict:
    """Return only aggregate evidence. Filing dates give no proof of visibility."""
    cfg = DatasetConfig.get_dataset_config("fi", "cda_bancos")
    member = cfg["csv_name_pattern"].format(year=period.year, month=period.month)
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            matches = [name for name in archive.namelist()
                       if name.rsplit("/", 1)[-1].casefold() == member.casefold()]
            if len(matches) != 1:
                raise ValueError(f"expected exactly one {member}")
            payload = archive.read(matches[0])

    funds = set()
    candidate = Counter()
    distinct = set()
    count = unresolved = missing_issuer = missing_value = unresolved_without_value = 0
    total = unidentified = Decimal(0)
    buckets = {30: Decimal(0), 90: Decimal(0), 180: Decimal(0)}
    missing_maturity = 0
    for row in positions(payload, period):
        count += 1
        funds.add(row["cnpj"])
        distinct.add(row["row_hash"])
        issuer = row["cnpj_emissor"]
        if issuer is not None:
            candidate[row["cnpj"], issuer, row["dt_venc"]] += 1
        else:
            unresolved += 1
            missing_issuer += row["issuer_as_filed"] is None
        amount = row["vl_merc_pos_final"]
        if amount is None:
            missing_value += 1
            unresolved_without_value += issuer is None
            continue
        total += amount
        if issuer is None:
            unidentified += amount
        if row["dt_venc"] is None:
            missing_maturity += 1
            continue
        days = (row["dt_venc"] - row["dt_comptc"]).days
        for horizon in buckets:
            if 0 <= days <= horizon:
                buckets[horizon] += amount

    return {
        "period": period.isoformat(), "member": matches[0], "parser_version": PARSER_VERSION,
        "archive_sha256": digest, "member_sha256": hashlib.sha256(payload).hexdigest(),
        "source_rows": count, "funds_or_classes": len(funds),
        "identical_extra_rows": count - len(distinct),
        "excess_rows_by_fund_issuer_maturity": candidate.total() - len(candidate),
        "missing_issuer": missing_issuer, "invalid_or_unsupported_issuer": unresolved - missing_issuer,
        "missing_market_value": missing_value,
        "reported_brl": str(total) if count > missing_value else None,
        "unresolved_issuer_without_value": unresolved_without_value,
        "unresolved_issuer_brl": (
            None if unresolved and unresolved == unresolved_without_value else str(unidentified)
        ),
        "valued_rows_without_maturity": missing_maturity,
        "cumulative_maturing_brl": {
            str(days): str(amount) if count > missing_value + missing_maturity else None
            for days, amount in buckets.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--month", required=True, help="one reporting month, YYYY-MM")
    args = parser.parse_args()
    try:
        period = date.fromisoformat(args.month + "-01")
    except ValueError:
        parser.error("expected YYYY-MM")
    if period.isoformat()[:7] != args.month or period.year < 2023:
        parser.error("expected YYYY-MM from 2023 onwards")
    print(json.dumps(audit(args.archive, period), indent=2))


if __name__ == "__main__":
    main()
