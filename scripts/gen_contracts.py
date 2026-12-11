"""Unified read-contract compiler across all SILO contract artifacts.

    python3 scripts/gen_contracts.py --check               # CI drift check (offline targets)
    python3 scripts/gen_contracts.py --write               # regenerate all offline targets
    python3 scripts/gen_contracts.py --write --with-db     # include live Postgres openapi.json
    python3 scripts/gen_contracts.py --check --target mcp_contract

Offline-derivable targets (run in dependency order):
  1. catalog_sql       -> src/store/analytical/19_api_contract.sql
  2. mcp_contract      -> supabase/functions/silo-mcp/contract.generated.ts
  3. sdk_contract      -> sdk/silo_client/contract.json
  4. openapi_v2        -> api-docs/v2/openapi.json
  5. v2_operation_docs -> api-docs/v2/{operations,specs,resources}/, endpoints.mdx,
                          operations-openapi.json, sdk/silo_client/operations.json,
                          llms.txt, docs.json

Database-backed target (included only with --with-db):
  - openapi            -> openapi.json (runs before mcp_contract and sdk_contract)

Each individual ``scripts/gen_*.py`` script continues to work standalone so
existing CI workflows and developer commands stay unbroken.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import (  # noqa: E402
    gen_catalog_sql,
    gen_mcp_contract,
    gen_openapi_v2,
    gen_sdk_contract,
    gen_v2_operation_docs,
)


@dataclass(frozen=True)
class Target:
    name: str
    description: str
    requires_db: bool
    runner: Callable[[bool, str | None], int]


def _run_simple(mod) -> Callable[[bool, str | None], int]:
    def _runner(check: bool, _dsn: str | None) -> int:
        return int(mod.main(["--check"] if check else []))

    return _runner


def _run_openapi(check: bool, dsn: str | None) -> int:
    # Imported lazily so offline --check/--write runs without psycopg2 installed.
    from scripts import gen_openapi

    resolved_dsn = dsn or os.environ.get("POSTGRES_URL") or os.environ.get("SILO_API_DATABASE_URL")
    if not resolved_dsn:
        print(
            "openapi requires --dsn or POSTGRES_URL / SILO_API_DATABASE_URL when --with-db is set",
            file=sys.stderr,
        )
        return 1
    argv = ["--dsn", resolved_dsn, "--out", str(gen_openapi.OUT)]
    if check:
        argv.append("--check")
    return int(gen_openapi.main(argv))


# Ordered by dependency: catalog_sql -> (optional openapi) -> mcp/sdk -> v2 openapi -> v2 docs.
TARGETS: tuple[Target, ...] = (
    Target(
        name="catalog_sql",
        description="api.catalog() block in src/store/analytical/19_api_contract.sql",
        requires_db=False,
        runner=_run_simple(gen_catalog_sql),
    ),
    Target(
        name="openapi",
        description="openapi.json from live Postgres schema api catalog (--with-db)",
        requires_db=True,
        runner=_run_openapi,
    ),
    Target(
        name="mcp_contract",
        description="supabase/functions/silo-mcp/contract.generated.ts",
        requires_db=False,
        runner=_run_simple(gen_mcp_contract),
    ),
    Target(
        name="sdk_contract",
        description="sdk/silo_client/contract.json",
        requires_db=False,
        runner=_run_simple(gen_sdk_contract),
    ),
    Target(
        name="openapi_v2",
        description="api-docs/v2/openapi.json",
        requires_db=False,
        runner=_run_simple(gen_openapi_v2),
    ),
    Target(
        name="v2_operation_docs",
        description="api-docs/v2 operation/resource pages, sdk/silo_client/operations.json, llms.txt, docs.json",
        requires_db=False,
        runner=_run_simple(gen_v2_operation_docs),
    ),
)

TARGETS_BY_NAME = {t.name: t for t in TARGETS}


def select_targets(
    requested: Sequence[str] | None = None,
    with_db: bool = False,
) -> list[Target]:
    """Return targets in dependency order, filtered by ``requested`` and ``with_db``."""
    if requested:
        wanted = set(requested)
        unknown = sorted(wanted - set(TARGETS_BY_NAME))
        if unknown:
            raise ValueError(f"unknown target(s): {', '.join(unknown)}")
        return [t for t in TARGETS if t.name in wanted]
    return [t for t in TARGETS if with_db or not t.requires_db]


def run_targets(
    targets: Sequence[Target],
    *,
    check: bool,
    dsn: str | None = None,
) -> int:
    """Execute each target in order.

    In ``--check`` mode, every selected target runs so all drift is reported in
    one pass. In ``--write`` mode, stop on the first failure so downstream
    generators do not read a broken upstream artifact.
    """
    failures: list[str] = []
    for target in targets:
        rc = target.runner(check, dsn)
        if rc != 0:
            failures.append(target.name)
            if not check:
                print(f"[gen_contracts] FAILED: {target.name} (exit {rc})", file=sys.stderr)
                return rc
    if failures:
        print(f"[gen_contracts] stale or failed targets: {', '.join(failures)}", file=sys.stderr)
        return 1
    mode = "checked" if check else "wrote"
    print(f"[gen_contracts] {mode} {len(targets)} target(s): {', '.join(t.name for t in targets)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify generated contracts are up to date (default)")
    mode.add_argument("--write", action="store_true", help="regenerate contract artifacts in place")
    ap.add_argument(
        "--with-db",
        action="store_true",
        help="include the live-DB OpenAPI generator (scripts/gen_openapi.py)",
    )
    ap.add_argument(
        "--dsn",
        default=None,
        help="Postgres DSN for --with-db (defaults to $POSTGRES_URL / $SILO_API_DATABASE_URL)",
    )
    ap.add_argument(
        "--target",
        action="append",
        choices=[t.name for t in TARGETS],
        help="run only the named target(s); repeatable",
    )
    ap.add_argument("--list", action="store_true", help="list available targets and exit")
    args = ap.parse_args(argv)

    if args.list:
        for t in TARGETS:
            tag = "db" if t.requires_db else "offline"
            print(f"{t.name:20s} [{tag:7s}] {t.description}")
        return 0

    check = not args.write
    targets = select_targets(args.target, with_db=args.with_db)
    return run_targets(targets, check=check, dsn=args.dsn)


if __name__ == "__main__":
    raise SystemExit(main())
