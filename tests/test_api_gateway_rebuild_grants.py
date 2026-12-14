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


def test_gateway_grants_match_direct_anon_grants_within_each_transaction():
    covered_files = set()
    for path in sorted(ANALYTICAL.glob("[0-9][0-9]_*.sql")):
        if path in {BOOTSTRAP, RECONCILIATION}:
            continue
        pieces = TRANSACTION.split(path.read_text(encoding="utf-8"))
        for idx in range(0, len(pieces), 2):
            anon, gateway = set(), set()
            for privilege, role_list in GRANT.findall(pieces[idx]):
                scope = " ".join(privilege.lower().split())
                roles = {role.strip().lower() for role in role_list.split(",")}
                if "api_gateway" in roles and scope != "usage on schema api":
                    assert GATEWAY_OBJECT.fullmatch(scope), (path.name, scope)
                    gateway.add(scope)
                if "anon" in roles and API_OBJECT.match(scope):
                    anon.add(scope)
            assert anon == gateway, (path.name, anon - gateway, gateway - anon)
            if anon:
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
