"""Regenerate or check every contract artifact from one command (#1309).

    python scripts/gen_contracts.py --list
    python scripts/gen_contracts.py --check              # exit 1 when any artifact is stale
    python scripts/gen_contracts.py --write              # rewrite the stale ones
    python scripts/gen_contracts.py --check --only sdk_contract
    POSTGRES_URL=... python scripts/gen_contracts.py --write --with-db   # openapi.json first

Each target is one of the per-generator scripts, which still run on their own;
this only runs them in dependency order. The offline targets read files in the
repository and never a database:

    catalog_sql        serve/catalog.py      -> api.catalog() in 19_api_contract.sql
    gateway_grants     analytical grants     -> exact v2 reconciliation list in file 54
    sdk_contract       openapi.json, the v2 registry -> sdk/silo_client/contract.json
    openapi_v2         v2 public and signed operations -> both OpenAPI descriptions
    v2_operation_docs  the v2 registry       -> operation and resource pages, llms.txt, docs.json

``--with-db`` adds ``openapi``: openapi.json from the live Postgres catalog
(``scripts/gen_openapi.py``; needs POSTGRES_URL, SILO_API_DATABASE_URL or
``--dsn``). It runs first, because sdk_contract reads its output.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # run as a script: make `scripts` importable
    sys.path.insert(0, str(ROOT))

OPENAPI = ROOT / "openapi.json"


def _catalog_sql(check: bool) -> int:
    from scripts import gen_catalog_sql

    return gen_catalog_sql.main(["--check"] if check else [])


def _gateway_grants(check: bool) -> int:
    from scripts import gen_gateway_grants

    path = gen_gateway_grants.TARGET
    updated = gen_gateway_grants.updated_sql()
    if updated == path.read_text(encoding="utf-8"):
        return 0
    if check:
        print("Gateway grants are stale. Run python scripts/gen_contracts.py --write", file=sys.stderr)
        return 1
    path.write_text(updated, encoding="utf-8")
    print(f"wrote {path.name}")
    return 0


def _sdk_contract(check: bool) -> int:
    from scripts import gen_sdk_contract

    return gen_sdk_contract.main(["--check"] if check else [])


def _openapi_v2(check: bool) -> int:
    from scripts import gen_openapi_v2, gen_signed_reads

    public = gen_openapi_v2.main(["--check"] if check else [])
    signed = gen_signed_reads.generate(check)
    return public or signed


def _v2_operation_docs(check: bool) -> int:
    from scripts import gen_v2_operation_docs

    try:
        gen_v2_operation_docs.main(["--check"] if check else [])
    except SystemExit as exc:  # it reports staleness by raising
        if exc.code in (None, 0):
            return 0
        print(exc.code if isinstance(exc.code, str) else "v2_operation_docs failed", file=sys.stderr)
        return 1
    return 0


def _openapi(check: bool, dsn: str) -> int:
    from scripts import gen_openapi

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = gen_openapi.main(["--dsn", dsn])
    if rc:
        return rc
    text = out.getvalue()
    current = OPENAPI.read_text(encoding="utf-8") if OPENAPI.exists() else ""
    if check:
        if current != text:
            print("openapi.json is stale against the database: run python scripts/gen_contracts.py --write --with-db",
                  file=sys.stderr)
            return 1
        return 0
    if current != text:
        OPENAPI.write_text(text, encoding="utf-8")
    print(f"wrote {OPENAPI.relative_to(ROOT)}")
    return 0


# Dependency order: an artifact runs after the ones it reads.
OFFLINE: dict[str, Callable[[bool], int]] = {
    "catalog_sql": _catalog_sql,
    "gateway_grants": _gateway_grants,
    "sdk_contract": _sdk_contract,
    "openapi_v2": _openapi_v2,
    "v2_operation_docs": _v2_operation_docs,
}
DB_TARGETS = ("openapi",)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="list targets in dependency order and exit")
    mode.add_argument("--check", action="store_true", help="exit 1 when any artifact is stale")
    mode.add_argument("--write", action="store_true", help="rewrite the artifacts")
    ap.add_argument("--with-db", action="store_true", help="also regenerate openapi.json from the live catalog")
    ap.add_argument(
        "--dsn",
        default=os.environ.get("POSTGRES_URL") or os.environ.get("SILO_API_DATABASE_URL"),
        help="Postgres connection string for --with-db. Defaults to $POSTGRES_URL / $SILO_API_DATABASE_URL.",
    )
    ap.add_argument(
        "--only",
        action="append",
        choices=[*DB_TARGETS, *OFFLINE],
        help="run only this target (repeatable); openapi also needs --with-db",
    )
    args = ap.parse_args(argv)

    if args.list:
        for name in (*DB_TARGETS, *OFFLINE):
            if not args.only or name in args.only:
                print(name, "(requires --with-db)" if name in DB_TARGETS else "(offline)")
        return 0

    wanted = set(args.only or [*OFFLINE, *(DB_TARGETS if args.with_db else ())])
    if "openapi" in wanted and not args.with_db:
        ap.error("openapi reads the live catalog: pass --with-db")
    if args.with_db and "openapi" in wanted and not args.dsn:
        ap.error("--with-db needs a DSN: set POSTGRES_URL (or SILO_API_DATABASE_URL), or pass --dsn")

    failed: list[str] = []
    if "openapi" in wanted:
        if _openapi(args.check, args.dsn):
            failed.append("openapi")
    for name, run in OFFLINE.items():
        if name in wanted and run(args.check):
            failed.append(name)
    if failed:
        verb = "stale" if args.check else "failed"
        print(f"{verb}: {', '.join(failed)}", file=sys.stderr)
        return 1
    if args.check:
        print(f"{len(wanted)} contract targets current: {', '.join(n for n in [*DB_TARGETS, *OFFLINE] if n in wanted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
