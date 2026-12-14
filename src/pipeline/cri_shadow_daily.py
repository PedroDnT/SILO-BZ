"""Run the paired CRI trial against a persistent private evidence directory."""

import argparse
import asyncio
import fcntl
import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from src.fetchers.fnet_fetcher import DEFAULT_BASE_URL, FnetFetcher
from src.pipeline.capture_filing_evidence import store_content
from src.pipeline.cri_shadow_collect import collect

ZONE = ZoneInfo("America/Sao_Paulo")
LOG = logging.getLogger(__name__)


def encode(data):
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_receipt(path):
    data = path.read_bytes()
    if path.stem != digest(data):
        raise ValueError(f"receipt digest mismatch: {path}")
    return json.loads(data)


def replace(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(path)


def start_trial(root, watchlist, catalog):
    inputs = {}
    for name, path in (("watchlist", watchlist), ("catalog", catalog)):
        raw = path.read_bytes()
        inputs[name] = str(
            store_content(root / "frozen", raw, ".json").relative_to(root)
        )
    catalog_record = json.loads(catalog.read_bytes())
    frozen = json.loads(watchlist.read_bytes())
    if (
        frozen["catalog"]["sha256"] != Path(inputs["catalog"]).stem
        or frozen["catalog"]["observed_at"] != catalog_record["observed_at"]
        or datetime.fromisoformat(catalog_record["observed_at"])
        > datetime.fromisoformat(frozen["starts_at"])
    ):
        raise ValueError("catalog does not match the pre-trial watchlist")
    for mapping in catalog_record["mappings"].values():
        key = mapping["receipt_sha256"]
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("invalid frozen catalog evidence digest")
        raw = (catalog.parent / "catalog-queries" / (key + ".json")).read_bytes()
        if digest(raw) != key:
            raise ValueError("catalog query digest mismatch")
        store_content(root / "frozen/catalog-queries", raw, ".json")
    config = root / "inputs.json"
    if config.exists() and json.loads(config.read_bytes()) != inputs:
        raise ValueError("state already belongs to a different frozen trial")
    replace(config, encode(inputs))


def due_days(start, end, now, sealed):
    if now < start:
        return []
    first = start.astimezone(ZONE).date()
    last = (end - timedelta(microseconds=1)).astimezone(ZONE).date()
    today = now.astimezone(ZONE).date()
    due = []
    for offset in range((min(today, last) - first).days + 1):
        day = first + timedelta(days=offset)
        if day not in sealed or (now < end and day >= today - timedelta(days=1)):
            due.append(day)
    return due


def closed_days(root):
    days = set()
    for path in (root / "attempts").glob("*/*.json"):
        rec = read_receipt(path)
        if rec["complete"] and rec["closed_interval"]:
            days.add(date.fromisoformat(rec["day"]))
    return days


def command(module, *args, allow_partial=False):
    proc = subprocess.run(
        [sys.executable, "-m", "src.pipeline." + module, *map(str, args)],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode and not (
        allow_partial and proc.returncode == 1 and proc.stdout.strip()
    ):
        raise subprocess.CalledProcessError(
            proc.returncode, proc.args, proc.stdout, proc.stderr
        )
    return proc.stdout.strip()


def receipt_command(module, directory, *args):
    stdout = command(module, *args, allow_partial=(module == "cri_shadow_catalog"))
    path = Path(stdout.splitlines()[-1]).resolve()
    if not path.is_relative_to(directory.resolve()):
        raise ValueError(f"{module} returned a receipt outside the requested directory")
    return path, read_receipt(path)


async def execute_day(root, day, watch, catalog, end, fetcher):
    day_text = day.isoformat()
    began = datetime.now(UTC)
    record = {
        "day": day_text,
        "started_at": began.isoformat(),
        "complete": False,
        "closed_interval": began >= end or began.astimezone(ZONE).date() > day,
    }
    try:
        receipt, ok = await collect(day, root / "source", fetcher)
        source = read_receipt(receipt)
        record["source_receipt"] = str(receipt.relative_to(root))
        if source["status"] == "register_error":
            raise ValueError("daily register failed; see source receipt")
        obs = receipt.parent / source["observations_path"]
        if digest(obs.read_bytes()) != source["observations_sha256"]:
            raise ValueError("observation digest mismatch")
        folder = root / "membership" / day_text
        member, metadata = receipt_command(
            "cri_shadow_catalog",
            folder,
            "daily",
            "--catalog",
            catalog,
            "--docket",
            receipt,
            "--day",
            day_text,
            "--output",
            folder,
        )
        record["membership_receipt"] = str(member.relative_to(root))
        folder = root / "comparisons" / day_text
        comparison, _ = receipt_command(
            "cri_shadow_compare",
            folder,
            "--watchlist",
            watch,
            "--observations",
            obs,
            "--membership",
            member,
            "--docket",
            receipt,
            "--day",
            day_text,
            "--output",
            folder,
        )
        record["comparison_receipt"] = str(comparison.relative_to(root))
        record["complete"] = bool(
            ok and source["day_docket_complete"] and metadata["complete"]
        )
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        record["error"] = (
            exc.stderr[-2000:]
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr
            else str(exc)
        )
        LOG.exception("Cannot complete CRI shadow collection for %s", day_text)
    record["finished_at"] = datetime.now(UTC).isoformat()
    location = store_content(root / "attempts" / day_text, encode(record), ".json")
    LOG.info("Daily attempt %s", location)
    return record["complete"]


def update_review_outputs(root, trial_id, watchlist):
    for mode, name in (("queue", "review-queue.json"), ("score", "scorecard.json")):
        with tempfile.TemporaryDirectory(dir=root) as temp:
            target = Path(temp) / name
            command(
                "cri_shadow_score",
                mode,
                "--trial-id",
                trial_id,
                "--comparisons",
                root / "comparisons",
                "--reviews",
                root / "reviews",
                "--watchlist",
                watchlist,
                "--output",
                target,
            )
            data = target.read_bytes()
            store_content(root / "reports" / mode, data, ".json")
            replace(root / name, data)


async def refresh(root):
    config = json.loads((root / "inputs.json").read_bytes())
    watch = root / config["watchlist"]
    catalog = root / config["catalog"]
    frozen = read_receipt(watch)
    read_receipt(catalog)
    if frozen["catalog"]["sha256"] != catalog.stem:
        raise ValueError("state catalog differs from the watchlist")
    start, end = (datetime.fromisoformat(frozen[k]) for k in ("starts_at", "ends_at"))
    if start.tzinfo is None or end.tzinfo is None or end - start != timedelta(days=30):
        raise ValueError("expected a frozen 30-day window with offset-aware bounds")
    for name in ("comparisons", "reviews"):
        (root / name).mkdir(exist_ok=True)
    began = datetime.now(UTC)
    days = due_days(start, end, began, closed_days(root))
    fetcher = FnetFetcher(base_url=DEFAULT_BASE_URL)
    outcomes = []
    for day in days:
        outcomes.append(await execute_day(root, day, watch, catalog, end, fetcher))
    update_review_outputs(root, frozen["trial_id"], watch)
    snapshot = {
        "trial_id": frozen["trial_id"],
        "starts_at": start.isoformat(),
        "ends_at": end.isoformat(),
        "observed_at": datetime.now(UTC).isoformat(),
        "attempted_days": [str(d) for d in days],
        "failed_days": [str(d) for d, ok in zip(days, outcomes, strict=True) if not ok],
        "closed_days": sorted(map(str, closed_days(root))),
    }
    snapshot["collection_finished"] = began >= end and not due_days(
        start, end, datetime.now(UTC), closed_days(root)
    )
    store_content(root / "reports" / "coverage", encode(snapshot), ".json")
    replace(root / "coverage.json", encode(snapshot))
    print(json.dumps(snapshot))
    return all(outcomes)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--init-watchlist", type=Path)
    p.add_argument("--init-catalog", type=Path)
    args = p.parse_args()
    if bool(args.init_watchlist) != bool(args.init_catalog):
        p.error("initialization requires both frozen inputs")
    logging.basicConfig(level=logging.INFO)
    root = args.state.resolve()
    if args.init_watchlist:
        root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.init_watchlist:
            start_trial(root, args.init_watchlist, args.init_catalog)
        return 0 if asyncio.run(refresh(root)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
