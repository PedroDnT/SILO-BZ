"""Compare the pinned August 2026 ZIPs with private FI exports. No DB or network."""

import argparse
import csv
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple
from zipfile import ZipFile

from src import cnpj
from src.parsers.validation import validate_cnpj
from src.store.blc5_nav import (
    AUGUST_BANK_SHA256,
    AUGUST_DAILY_SHA256,
    AUGUST_NAV_SHA256,
    AUGUST_SUBCLASS_SHA256,
    nav_digest,
    subclass_digest,
)

BANK_MEMBER = "cda_fi_BLC_5_202608.csv"
DAILY_MEMBER = "inf_diario_fi_202608.csv"


class Exposure(NamedTuple):
    lots: int
    gross: Decimal


class Observation(NamedTuple):
    day: date
    nav: Decimal


Snapshot = dict[tuple[str, str], Observation]


def _archive_rows(path, digest, name):
    # Hash the very bytes parsed, before any decompression. A different edition
    # needs its own reconciliation. Do not silently refresh the August pins.
    with path.open("rb") as source:
        data = source.read(32 * 1024 * 1024 + 1)
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"unexpected archive revision for {name}")
    with ZipFile(io.BytesIO(data)) as zf:
        if zf.namelist().count(name) != 1:
            raise ValueError(f"expected one {name}")
        with zf.open(name) as member, io.TextIOWrapper(member, encoding="latin-1", newline="") as f:
            rows = csv.DictReader(f, delimiter=";", strict=True)
            for row in rows:
                if None in row or None in row.values():
                    raise ValueError(f"ragged row in {name}")
                yield row


def _holder(value):
    if value not in cnpj.forms(value):
        raise ValueError("invalid filing identifier")
    return cnpj.exact(value)


def _amount(value):
    if not re.fullmatch(r"-?[0-9]{1,20}(?:\.[0-9]{1,6})?", value):
        raise ValueError("invalid BRL amount")
    return Decimal(value)


def _day(value):
    if not re.fullmatch(r"2026-08-(?:0[1-9]|[12][0-9]|3[01])", value):
        raise ValueError("expected an August 2026 date")
    return date.fromisoformat(value)


def _exposures(rows) -> tuple[dict[str, Exposure], dict]:
    # Independent of the production parser and the staged lots. Count every
    # occurrence. Do not collapse repeated titles or read any other CDA block.
    bank = {}
    issuers = set()
    count = 0
    for count, row in enumerate(rows, 1):
        if row["DT_COMPTC"] != "2026-08-31":
            raise ValueError("unexpected bank date")
        holder = _holder(row["CNPJ_FUNDO_CLASSE"])
        issuers.add(_holder(row["CNPJ_EMISSOR"]))
        lots, gross = bank.get(holder, Exposure(0, Decimal(0)))
        bank[holder] = Exposure(lots + 1, gross + _amount(row["VL_MERC_POS_FINAL"]))
    if not bank or not all(map(validate_cnpj, issuers | bank.keys())):
        raise ValueError("empty bank filing or invalid bank participant")
    accepted = sum(b.lots for b in bank.values())
    if count != accepted:
        raise ValueError("incomplete August lot reconciliation")
    return bank, dict(issuers=len(issuers), source_rows=count, rejected_rows=count - accepted)


def _snapshot(rows, holders) -> Snapshot:
    # Resolve dual labels at the *day* grain first. A null winner on that
    # date falls back to an earlier non-null day, not the losing label.
    daily = {}
    for row in rows:
        holder = _holder(row["CNPJ_FUNDO_CLASSE"])
        if holder not in holders:
            continue
        preferred = row["TP_FUNDO_CLASSE"] in {"CLASSES - FIF", "CLASSE FIF/FAPI"}
        key = holder, row["ID_SUBCLASSE"].strip(), _day(row["DT_COMPTC"]), preferred
        amount = row["VL_PATRIM_LIQ"]
        nav = _amount(amount) if amount else None
        if key in daily and daily[key] != nav:
            raise ValueError("ambiguous daily NAV")
        daily[key] = nav
    latest = {}
    for (holder, subclass, day, preferred), nav in daily.items():
        if not preferred and (holder, subclass, day, True) in daily:
            continue
        key = holder, subclass
        if nav is not None and (key not in latest or day > latest[key].day):
            latest[key] = Observation(day, nav)
    return latest


def _export(path, header, hashes, label):
    data = path.read_bytes()
    hashes[label] = sha256(data).hexdigest()
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    columns = header.split(",")
    if next(rows, None) != columns:
        raise ValueError(f"expected header {header}")
    for row in rows:
        if len(row) != len(columns) or cnpj.exact(row[0]) != row[0]:
            raise ValueError("invalid exported row or identifier")
        yield row


def _stored(path, holders, hashes) -> Snapshot:
    snapshot = {}
    header = "cnpj,id_subclasse,dt_comptc,vl_patrim_liq"
    for holder, subclass, day, nav in _export(path, header, hashes, "daily_before"):
        key = holder, subclass
        if holder not in holders or key in snapshot:
            raise ValueError("duplicate or out-of-scope daily key")
        if subclass != subclass.strip() or subclass.startswith(("=", "+", "-", "@")):
            raise ValueError("unexpected subclass text")
        snapshot[key] = Observation(_day(day), _amount(nav))
    if not snapshot:
        raise ValueError("empty daily export")
    return snapshot


_DAILY_FIELDS = ("tp_fundo", "vl_total", "vl_quota", "vl_patrim_liq", "captc_dia", "resg_dia",
                 "nr_cotst", "raw_id_subclasse")
_MONTH_HEADER = "cnpj,dt_comptc,id_subclasse," + ",".join(_DAILY_FIELDS)
_CHANGE_HEADER = ("cnpj", "dt_comptc", "id_subclasse", "change", "bank_holder", "changed_fields",
                  *(prefix + field for field in _DAILY_FIELDS for prefix in ("stored_", "archive_")))


def _daily_values(sub, label, total, quota, nav, inflow, outflow, count, raw_sub):
    for text in (sub, label, raw_sub):
        if text != text.strip() or text.startswith(("=", "+", "-", "@")) or any(c in text for c in "\r\n\x00"):
            raise ValueError("invalid daily text")
    if (quota and not re.fullmatch(r"-?[0-9]{1,16}(?:[.][0-9]{1,12})?", quota)
            or count and not re.fullmatch(r"[0-9]{1,10}", count)):
        raise ValueError("invalid quota or holder count")

    def amount(value):
        return _amount(value) if value else None

    return (label, amount(total), Decimal(quota) if quota else None, amount(nav),
            amount(inflow), amount(outflow), int(count) if count else None, raw_sub)


def _month_changes(rows, path, holders, etfs, hashes):
    """Compare all August daily keys, including non-bank funds and null NAV days.

    Read the pinned source independently of the ingestor. No dual labels occur
    in this specific edition. Require sorted, unique prior keys to stream the
    second side. A residual source label is evidence, never a substitute key.
    """
    target = {}
    for r in rows:
        sub = r["ID_SUBCLASSE"]
        key = _holder(r["CNPJ_FUNDO_CLASSE"]), _day(r["DT_COMPTC"]), sub
        if key in target:
            raise ValueError("duplicate August archive key")
        target[key] = _daily_values(sub, r["TP_FUNDO_CLASSE"], r["VL_TOTAL"], r["VL_QUOTA"],
                                    r["VL_PATRIM_LIQ"], r["CAPTC_DIA"], r["RESG_DIA"], r["NR_COTST"], "")
    funds = {key[0] for key in target}
    days = {key[1] for key in target}
    changes, snapshot = [], {}
    counts = Counter()
    previous = None
    gone_funds, gone_dates = set(), set()

    def compare(key, old, new):
        if old == new:
            counts["unchanged"] += 1
            return
        kind = "archive_only" if old is None else "stored_only" if new is None else "value_changed"
        counts[kind] += 1
        fields = []
        change = dict(cnpj=key[0], dt_comptc=key[1], id_subclasse=key[2],
                      bank_holder=key[0] in holders, change=kind)
        for i, name in enumerate(_DAILY_FIELDS):
            a, b = old[i] if old else None, new[i] if new else None
            change["stored_" + name], change["archive_" + name] = a, b
            if old and new and a != b:
                fields.append(name)
        change["changed_fields"] = " ".join(fields)
        changes.append(change)

    for c, day, sub, *data in _export(path, _MONTH_HEADER, hashes, "month_before"):
        key = c, _day(day), sub
        if previous and key <= previous:
            raise ValueError("expected sorted, unique daily records")
        previous = key
        old = _daily_values(sub, *data)
        if c not in funds:
            gone_funds.add(c)
        if key[1] not in days:
            gone_dates.add(key[1])
        if c in holders and c not in etfs and old[3] is not None:
            snapshot[c, sub] = Observation(key[1], old[3])
        compare(key, old, target.pop(key, None))
    if not previous:
        raise ValueError("empty August month export")
    for key, new in target.items():
        compare(key, None, new)
    changes.sort(key=lambda r: (r["cnpj"], r["dt_comptc"], r["id_subclasse"]))
    return snapshot, changes, dict(keys=counts, missing_whole_funds=len(gone_funds),
                                   missing_whole_dates=len(gone_dates))


def _facts(path, holders, hashes):
    facts = {}
    for holder, nav in _export(path, "cnpj,pl", hashes, "facts_before"):
        if holder in facts:
            raise ValueError("duplicate monthly fact")
        facts[holder] = _amount(nav) if nav else None
    if set(facts) != holders:
        raise ValueError("monthly export must cover precisely the bank holders")
    return facts


def _totals(snapshot: Snapshot):
    totals = Counter()
    for (holder, _), obs in snapshot.items():
        totals[holder] += obs.nav
    return totals


def _weight(gross, nav):
    return 100 * gross / nav if nav is not None and nav > 0 else None


def _delta(after, before):
    return after - before if after is not None and before is not None else None


def _status(gross, nav):
    if nav is None:
        return "missing"
    if nav <= 0:
        return "nonpositive"
    return "above_nav" if gross > nav else "ordinary"


def _change(before, after):
    if before is None:
        return "archive_only"
    if after is None:
        return "stored_only"
    if before.day != after.day:
        return "date_changed" if before.nav == after.nav else "date_and_value_changed"
    return "unchanged" if before.nav == after.nav else "value_changed"


def _group(changes):
    if not changes:
        return "unchanged"
    extra_blank = ("", "stored_only") in changes
    other = changes - {("", "stored_only")}
    if any(kind in ("archive_only", "stored_only") for _, kind in other):
        return "other_key_changes"
    if extra_blank:
        return "extra_blank_and_changed_shared" if other else "extra_blank_only"
    return "changed_shared_only"


def _summary(bank, source, target):
    changed = [c for c in bank if source.get(c) != target.get(c)]
    unchanged = bank.keys() - set(changed)
    differences = [
        _delta(_weight(bank[c].gross, target.get(c)), _weight(bank[c].gross, source.get(c)))
        for c in changed
    ]
    comparable = [c for c in changed if source.get(c) is not None and target.get(c) is not None]
    return {
        "changed_holders": len(changed),
        "affected_lots": sum(bank[c].lots for c in changed),
        "affected_gross_brl": sum((bank[c].gross for c in changed), Decimal(0)),
        "unchanged_holders": len(unchanged),
        "unchanged_lots": sum(bank[c].lots for c in unchanged),
        "unchanged_gross_brl": sum((bank[c].gross for c in unchanged), Decimal(0)),
        "category_changes": sum(_status(bank[c].gross, source.get(c))
                                != _status(bank[c].gross, target.get(c)) for c in changed),
        "changed_with_both_navs": len(comparable),
        "before_minus_after_brl": (
            sum((source[c] - target[c] for c in comparable), Decimal(0))
            if comparable or not changed else None
        ),
        "max_abs_weight_change_pp": max((abs(d) for d in differences if d is not None), default=None),
    }


def _categories(holders, field):
    totals = {}
    for status in ("missing", "nonpositive", "above_nav", "ordinary"):
        rows = [row for row in holders if row[field] == status]
        totals[status] = dict(
            holders=len(rows), lots=sum(row["lots"] for row in rows),
            gross_brl=sum((row["gross_brl"] for row in rows), Decimal(0)),
        )
    return totals


def _report(bank, snapshot, stored=None, facts=None):
    target = _totals(snapshot)
    before = _totals(stored) if stored is not None else {}

    def holder_digest(navs):
        return nav_digest((c, *b, navs.get(c)) for c, b in bank.items())

    def key_digest(keys):
        return subclass_digest((*key, *obs) for key, obs in keys.items())

    summary = {
        "period": "2026-08",
        "holders": len(bank),
        "lots": sum(b.lots for b in bank.values()),
        "gross_brl": sum(b.gross for b in bank.values()),
        "bank_sha256": AUGUST_BANK_SHA256,
        "daily_sha256": AUGUST_DAILY_SHA256,
        "nav_sha256": holder_digest(target),
        "subclass_sha256": key_digest(snapshot),
        "stored_subclass_sha256": key_digest(stored) if stored is not None else None,
        "stored_nav_sha256": holder_digest(before) if stored is not None else None,
        "fact_nav_sha256": holder_digest(facts) if facts is not None else None,
        "archive_keys": len(snapshot),
        "archive_blank_keys": sum(s == "" for _, s in snapshot),
        "stored_keys": len(stored) if stored is not None else None,
        "stored_blank_keys": sum(s == "" for _, s in stored) if stored is not None else None,
        "daily_to_archive": _summary(bank, before, target) if stored is not None else None,
        "fact_to_archive": _summary(bank, facts, target) if facts is not None else None,
        "fact_to_daily": _summary(bank, facts, before)
        if facts is not None and stored is not None else None,
    }
    subclasses = []
    changes = defaultdict(set)
    for key in sorted(snapshot.keys() | (stored or {}).keys()):
        c, subclass = key
        old, new = (stored or {}).get(key), snapshot.get(key)
        change = _change(old, new) if stored is not None else "unchecked"
        if change not in ("unchecked", "unchanged"):
            changes[c].add((subclass, change))
        subclasses.append(dict(
            cnpj=c, id_subclasse=subclass, change=change,
            stored_date=old and old.day, archive_date=new and new.day,
            stored_brl=old and old.nav, archive_brl=new and new.nav,
        ))
    holders = []
    for c, (lots, gross) in sorted(bank.items()):
        old, new, fact = before.get(c), target.get(c), (facts or {}).get(c)
        w0, w1, wf = _weight(gross, old), _weight(gross, new), _weight(gross, fact)
        holders.append(dict(
            cnpj=c, lots=lots, gross_brl=gross,
            subclass_change=_group(changes[c]) if stored is not None else "unchecked",
            daily_before_brl=old, fact_before_brl=fact, archive_nav_brl=new,
            change_from_daily_brl=_delta(new, old), change_from_fact_brl=_delta(new, fact),
            daily_before_pct=w0, fact_before_pct=wf, archive_weight_pct=w1,
            change_from_daily_pp=_delta(w1, w0), change_from_fact_pp=_delta(w1, wf),
            daily_status=_status(gross, old) if stored is not None else "unchecked",
            fact_status=_status(gross, fact) if facts is not None else "unchecked",
            archive_status=_status(gross, new),
        ))
    summary["key_changes"] = Counter(row["change"] for row in subclasses)
    summary["holder_changes"] = Counter(row["subclass_change"] for row in holders)
    summary["archive_categories"] = _categories(holders, "archive_status")
    summary["daily_categories"] = _categories(holders, "daily_status") if stored is not None else None
    summary["fact_categories"] = _categories(holders, "fact_status") if facts is not None else None
    return summary, holders, subclasses


def _private_file(path):
    return open(path, "x", encoding="utf-8", newline="",
                opener=lambda name, flags: os.open(name, flags, 0o600))


def _write(output, summary, holders, subclasses, daily_changes=None):
    if output.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("keep private evidence outside the checkout")
    output.mkdir(mode=0o700)
    summary["output_sha256"] = {}
    files = [("holders.csv", holders, holders[0]), ("subclasses.csv", subclasses, subclasses[0])]
    if daily_changes is not None:
        files.append(("daily_changes.csv", daily_changes, _CHANGE_HEADER))
    for name, rows, columns in files:
        path = output / name
        with _private_file(path) as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        summary["output_sha256"][name] = sha256(path.read_bytes()).hexdigest()
    # Write the manifest last. Without it an interrupted export is incomplete.
    with _private_file(output / "summary.json") as stream:
        json.dump(summary, stream, default=str, sort_keys=True, indent=2)
        stream.write("\n")


def preview(bank_archive, daily_archive, output, *, daily_before=None, facts_before=None,
            etfs_before=None, month_before=None):
    """The only writes are new evidence files in a private directory."""
    hashes = {}
    with localcontext(Context(prec=48)):
        bank, profile = _exposures(_archive_rows(bank_archive, AUGUST_BANK_SHA256, BANK_MEMBER))
        holders = set(bank)
        etfs = {c for c, in _export(etfs_before, "cnpj", hashes, "etfs_before")} if etfs_before else set()
        snapshot = _snapshot(_archive_rows(daily_archive, AUGUST_DAILY_SHA256, DAILY_MEMBER),
                             holders - etfs)
        stored = _stored(daily_before, holders - etfs, hashes) if daily_before else None
        facts = _facts(facts_before, holders, hashes) if facts_before else None
        changes = month_summary = None
        if month_before:
            full, changes, month_summary = _month_changes(
                _archive_rows(daily_archive, AUGUST_DAILY_SHA256, DAILY_MEMBER),
                month_before, holders, etfs, hashes)
            if stored is not None and stored != full:
                raise ValueError("inconsistent daily and month exports")
            stored = full
        summary, rows, keys = _report(bank, snapshot, stored, facts)
        summary["daily_changes"] = month_summary
    if (summary["nav_sha256"] != AUGUST_NAV_SHA256
            or summary["subclass_sha256"] != AUGUST_SUBCLASS_SHA256):
        raise ValueError("August evidence does not match the pinned holder and subclass digests")
    summary.update(profile)
    summary["export_sha256"] = hashes
    summary["bank_holders_in_etf_registry"] = len(holders & etfs) if etfs_before else None
    _write(output, summary, rows, keys, changes)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank-archive", required=True, type=Path)
    parser.add_argument("--daily-archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="new private directory")
    parser.add_argument("--daily-before", type=Path, help="latest non-null August NAV per FI subclass")
    parser.add_argument("--facts-before", type=Path, help="one August FI fact per bank holder")
    parser.add_argument("--etfs-before", type=Path, help="ETF registry CNPJs to exclude")
    parser.add_argument("--month-before", type=Path, help="full August FI daily projection, sorted by key")
    args = parser.parse_args()
    preview(**vars(args))


if __name__ == "__main__":
    main()
