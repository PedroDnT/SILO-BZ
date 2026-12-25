"""Preserve the additive gateway grants as each API rebuild commits."""

import re
from pathlib import Path


ANALYTICAL = Path(__file__).resolve().parents[1] / "src/store/analytical"
BOOTSTRAP = ANALYTICAL / "00_api_gateway_role.sql"
RECONCILIATION = ANALYTICAL / "54_api_gateway_access.sql"
API_OBJECT = re.compile(r"(?:execute on function|select on(?: table)?) api\.")
GATEWAY_OBJECT = re.compile(
    r"(?:execute on function api\.\w+\s*\([^()]*\)|select on(?: table)? api\.\w+(?:\s*,\s*api\.\w+)*)"
)
GRANT = re.compile(r"^grant\s+(.+?)\s+to\s+([\w,\s]+);", re.I | re.M | re.S)
TRANSACTION = re.compile(r"^(begin|commit);\s*$", re.I | re.M)


def test_gateway_grants_match_authenticated_grants_within_each_transaction():
    covered_files = set()
    for path in sorted(ANALYTICAL.glob("[0-9][0-9]_*.sql")):
        if path in {BOOTSTRAP, RECONCILIATION}:
            continue
        pieces = TRANSACTION.split(path.read_text(encoding="utf-8"))
        for idx in range(0, len(pieces), 2):
            signed_in, gateway = set(), set()
            for privilege, role_list in GRANT.findall(pieces[idx]):
                scope = " ".join(privilege.lower().split())
                roles = {role.strip().lower() for role in role_list.split(",")}
                if "api_gateway" in roles and scope != "usage on schema api":
                    assert GATEWAY_OBJECT.fullmatch(scope), (path.name, scope)
                    gateway.add(scope)
                if "anon" in roles:
                    # API v1 is retired (#1065): nothing in schema api goes to anon.
                    assert not API_OBJECT.match(scope) and "schema api" not in scope, (path.name, scope)
                if "authenticated" in roles and API_OBJECT.match(scope):
                    signed_in.add(scope)
            assert signed_in == gateway, (path.name, signed_in - gateway, gateway - signed_in)
            if signed_in:
                assert idx and pieces[idx - 1].lower() == "begin", path.name
                assert idx + 1 < len(pieces) and pieces[idx + 1].lower() == "commit", path.name
                covered_files.add(path.name)
    assert {"19_api_contract.sql", "39_api_tiers.sql"} <= covered_files


def test_bootstrap_and_standalone_reconciliation_require_the_same_safe_role():
    bootstrap = BOOTSTRAP.read_text(encoding="utf-8")
    reconcile = RECONCILIATION.read_text(encoding="utf-8")
    check = re.compile(
        r"\s+SELECT oid INTO gateway_oid FROM pg_roles.*?GRANT api_gateway TO authenticator;\s+END IF;",
        re.S,
    )
    assert check.search(bootstrap).group() == check.search(reconcile).group()
    first_definition = ANALYTICAL / "19_api_contract.sql"
    assert BOOTSTRAP.name < first_definition.name


def test_api_v1_revoke_is_in_the_migration_and_the_schema_snapshot():
    store = ANALYTICAL.parent
    for path in (store / "migrations/100_retire_api_v1_anon.sql", store / "schema.sql"):
        sql = path.read_text(encoding="utf-8")
        for stmt in (
            "REVOKE ALL ON ALL TABLES IN SCHEMA api FROM anon;",
            "REVOKE ALL ON ALL ROUTINES IN SCHEMA api FROM anon;",
            "REVOKE ALL ON SCHEMA api FROM anon;",
        ):
            assert stmt in sql, (path.name, stmt)
        # authenticated is the gateway's signed-in path and must keep its grants.
        assert not re.search(r"IN SCHEMA api FROM[^;]*authenticated|ON SCHEMA api FROM[^;]*authenticated", sql)
