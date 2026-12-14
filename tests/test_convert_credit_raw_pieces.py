"""One-time move of old B3 credit raw files from inline raw_csv to pieces (#1427)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts import convert_credit_raw_pieces as c

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/daily_ingest.yml"

from src.parsers.b3_credit import FIELDS  # noqa: E402

HEADER = ";".join(FIELDS.values()) + "\n"


def _file(*days: str) -> str:
    """A minimal export: the full header, then one row per day (trade date first)."""
    filler = ";".join(["x"] * (len(FIELDS) - 1))
    return HEADER + "".join(f"{d};{filler}\n" for d in days)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _DB:
    """Just enough of the three tables for the script's statements."""

    def __init__(self, captures: dict, break_piece: bool = False):
        self.captures = {k: {"raw": raw, "sha": sha, "pieces": None} for k, (raw, sha) in captures.items()}
        self.pieces: dict[str, str] = {}
        self.manifest: dict[tuple, str] = {}
        self.break_piece = break_piece
        self.log: list[str] = []
        self.snapshot = None


class _Cur:
    def __init__(self, db: _DB):
        self.db, self._rows, self.rowcount = db, [], 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        db, q = self.db, " ".join(sql.split())
        db.log.append(q)
        if q == "BEGIN":
            db.snapshot = ({k: dict(v) for k, v in db.captures.items()}, dict(db.pieces), dict(db.manifest))
        elif q == "ROLLBACK":
            db.captures, db.pieces, db.manifest = db.snapshot
        elif q.startswith("SELECT capture_id FROM"):
            self._rows = [(k,) for k, v in db.captures.items() if v["raw"] is not None]
        elif q.startswith("SELECT count(*) FROM b3_credit_capture WHERE"):
            self._rows = [(sum(v["raw"] is not None for v in db.captures.values()),)]
        elif q.startswith("SELECT raw_csv, payload_sha256"):
            v = db.captures[params[0]]
            self._rows = [(v["raw"], v["sha"])] if v["raw"] is not None else []
        elif q.startswith("INSERT INTO b3_credit_raw_piece"):
            sha, _, body = params
            db.pieces.setdefault(sha, body + ("X" if db.break_piece else ""))
        elif q.startswith("INSERT INTO b3_credit_capture_piece"):
            db.manifest[(params[0], params[1])] = params[2]
        elif q.startswith("SELECT count(*), encode"):
            parts = [db.pieces[sha] for (cid, _), sha in sorted(db.manifest.items()) if cid == params[0]]
            whole = "".join(parts)
            self._rows = [(len(parts), _sha(whole), len(whole.encode("utf-8")))]
        elif q.startswith("UPDATE b3_credit_capture"):
            n, cid, sha = params
            v = db.captures[cid]
            hit = v["raw"] is not None and v["sha"] == sha
            if hit:
                v["raw"], v["pieces"] = None, n
            self.rowcount = int(hit)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _Client:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _Cur(self.db)

    def closeall(self):
        pass


def _two_overlapping():
    a, b = _file("05/10/2026", "06/10/2026"), _file("06/10/2026", "07/10/2026")
    return {"a": (a, _sha(a)), "b": (b, _sha(b))}


def test_dry_run_writes_nothing_and_reports_the_shared_session_once():
    db = _DB(_two_overlapping())
    result = c.convert(_Client(db), apply=False)
    assert result["converted"] == 2 and not result["refused"]
    assert all(v["raw"] is not None for v in db.captures.values())
    assert not db.pieces and not db.manifest
    # header + 06/10 are shared: 6 pieces listed, 4 distinct
    assert result["pieces"] == 6
    assert result["distinct_bytes"] < result["inline_bytes"]


def test_apply_clears_raw_csv_only_after_the_rebuilt_file_matches():
    db = _DB(_two_overlapping())
    result = c.convert(_Client(db), apply=True)
    assert result["converted"] == 2 and not result["refused"]
    assert len(db.pieces) == 4  # header, 05/10, 06/10 (once), 07/10
    for cid, (raw, _) in _two_overlapping().items():
        v = db.captures[cid]
        assert v["raw"] is None and v["pieces"] == 3
        rebuilt = "".join(db.pieces[s] for (k, _), s in sorted(db.manifest.items()) if k == cid)
        assert rebuilt == raw
    assert any(q.startswith("VACUUM b3_credit_capture") for q in db.log)


def test_a_rerun_converts_nothing_more():
    db = _DB(_two_overlapping())
    c.convert(_Client(db), apply=True)
    assert c.convert(_Client(db), apply=True)["converted"] == 0


def test_a_file_whose_hash_is_not_its_payload_sha_stays_inline():
    raw = _file("05/10/2026")
    db = _DB({"a": (raw, "0" * 64)})
    result = c.convert(_Client(db), apply=True)
    assert result["converted"] == 0 and "a" in result["refused"]
    assert db.captures["a"]["raw"] == raw and not db.manifest


def test_a_rebuilt_file_that_differs_rolls_the_capture_back():
    raw = _file("05/10/2026")
    db = _DB({"a": (raw, _sha(raw))}, break_piece=True)
    result = c.convert(_Client(db), apply=True)
    assert "a" in result["refused"]
    assert db.captures["a"]["raw"] == raw
    assert not db.pieces and not db.manifest  # rolled back


def test_main_fails_when_a_capture_is_left_inline(monkeypatch):
    raw = _file("05/10/2026")
    db = _DB({"a": (raw, "0" * 64)})
    monkeypatch.setattr("src.store.pg_client.get_pg_client", lambda: _Client(db))
    with pytest.raises(SystemExit):
        c.main(["--apply"])


@pytest.mark.parametrize("batch", ["0", "-5"])
def test_a_batch_below_one_is_refused_before_any_connection(monkeypatch, batch):
    monkeypatch.setattr("src.store.pg_client.get_pg_client", lambda: pytest.fail("must not connect"))
    with pytest.raises(SystemExit):
        c.main(["--apply", "--batch", batch])


def test_the_workflow_offers_the_three_modes_each_on_its_own_step():
    yaml = pytest.importorskip("yaml")
    spec = yaml.safe_load(WORKFLOW.read_text())
    options = spec[True]["workflow_dispatch"]["inputs"]["mode"]["options"]
    steps = spec["jobs"]["ingest"]["steps"]
    names = [x.get("name") for x in steps]
    for mode, flag in (("credit-raw-pieces", None), ("credit-raw-pieces-apply", "--apply"),
                       ("credit-raw-vacuum-full", "--vacuum-full-only")):
        assert mode in options
        mine = [x for x in steps if f"mode == '{mode}'" in str(x.get("if", ""))]
        assert len(mine) == 1
        run = mine[0]["run"]
        assert "scripts/convert_credit_raw_pieces.py" in run
        assert (flag in run) if flag else ("--" not in run)
        assert names.index("Apply schema + migrations") < names.index(mine[0]["name"])
