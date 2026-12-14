"""`execute_sql` for the live checks. Two backends, both opt-in:

SILO_RECON_DATABASE_URL  a connection as a role that cannot write (see the docs).
SILO_RECON_SNAPSHOT      a JSON list of {id,bad,total,detail} rows saved from the
                         Supabase MCP `execute_sql` run of `checks.py`'s SQL.

POSTGRES_URL is never read: one CI job points it at a scratch database. This does
not use pg_client, which connects with the ingest's write credential.
"""

import json
import os

import pytest


def _live(url):
    import psycopg2

    conn = psycopg2.connect(url, connect_timeout=15)
    conn.set_session(readonly=True, autocommit=True)
    with conn.cursor() as cur:
        cur.execute("SET statement_timeout = '240s'")
        # A read-only session can be switched back by its owner; the role's grants cannot.
        cur.execute("SELECT has_table_privilege('public.cvm_fi_diario', 'INSERT, UPDATE, DELETE')")
        if cur.fetchone()[0] and os.getenv("SILO_RECON_ALLOW_WRITE_ROLE") != "1":
            conn.close()
            pytest.fail("SILO_RECON_DATABASE_URL role can write. Use a read-only role.", pytrace=False)

    def execute_sql(check):
        with conn.cursor() as cur:
            cur.execute(check.sql)
            return cur.fetchone()

    return conn, execute_sql


@pytest.fixture(scope="session")
def execute_sql():
    snapshot, url = os.getenv("SILO_RECON_SNAPSHOT"), os.getenv("SILO_RECON_DATABASE_URL")
    if snapshot:
        with open(snapshot) as fh:
            rows = {r["id"]: r for r in json.load(fh)}

        def from_snapshot(check):
            r = rows[check.id]  # a missing check is an error, never a pass
            return r["bad"], r["total"], r.get("detail")

        yield from_snapshot
    elif url:
        conn, fn = _live(url)
        yield fn
        conn.close()
    else:
        pytest.skip("set SILO_RECON_DATABASE_URL or SILO_RECON_SNAPSHOT")
