"""The pilot pins two different populations. No real holder files are needed."""

import csv
import json
import sys
from datetime import date
from decimal import Decimal
from hashlib import sha256
from zipfile import ZipFile

import pytest

from scripts import blc5_nav_preview as preview
from scripts.blc5_nav_preview import Exposure, Observation
from src.store import blc5_nav as evidence
from src.store.blc5_nav import nav_digest, subclass_digest

A = "12345678000190"
B = "98765432000110"
DAY = date(2026, 8, 31)
EARLY = date(2026, 8, 28)
ONE = Decimal("1.00")


def test_canonical_rows_are_scale_and_order_independent_but_identity_and_revision_bound(monkeypatch):
    original = [(A, 2, Decimal("10.20"), Decimal("100")), (B, 1, ONE, None)]
    digest = nav_digest(original)
    revisions = f"{evidence.AUGUST_BANK_SHA256}\n{evidence.AUGUST_DAILY_SHA256}\n"
    data = f"fi/cda_bancos/2026-08\n{revisions}{A},2,10.2,100\n{B},1,1,null\n"
    assert digest == sha256(data.encode("ascii")).hexdigest()
    assert digest == nav_digest([(B, 1, ONE, None), (A, 2, Decimal("10.2000"), Decimal("1e2"))])
    for changed in [
        [(B, 2, Decimal("10.20"), Decimal("100")), (A, 1, ONE, None)],
        [(A, 2, Decimal("10.20"), Decimal("100.000001")), original[1]],
        [(A, 2, Decimal("10.200001"), Decimal("100")), original[1]],
        [original[0], (B, 1, ONE, Decimal("-0.00"))],
        [original[0], (B, 2, ONE, None)],
        original[:1],
    ]:
        assert digest != nav_digest(changed)
    key = [(A, "", DAY, Decimal("-0.00")), (A, "B", EARLY, ONE)]
    keys = subclass_digest(key)
    data = (f"fi/inf_diario/2026-08\n{revisions}"
            f'["{A}","","2026-08-31","0"]\n["{A}","B","2026-08-28","1"]\n')
    assert keys == sha256(data.encode("ascii")).hexdigest()
    assert keys == subclass_digest([key[1], (A, "", DAY, Decimal(0))])
    assert keys != subclass_digest([(A, "C", DAY, Decimal(0)), key[1]])
    assert keys != subclass_digest([key[0], (A, "B", DAY, ONE)])
    for name in ("AUGUST_BANK_SHA256", "AUGUST_DAILY_SHA256"):
        with monkeypatch.context() as patch:
            patch.setattr(evidence, name, "f" * 64)
            assert digest != nav_digest(original)
            assert keys != subclass_digest(key)


@pytest.mark.parametrize("rows", [
    [], [(A, 1, ONE, ONE)] * 2, [("bad", 1, ONE, ONE)], [(A, 0, ONE, ONE)],
    [(A, True, ONE, ONE)], [(A, 1, 1.0, ONE)], [(B, 1, ONE, Decimal("NaN"))],
    [(B, 1, Decimal("Infinity"), None)],
])
def test_invalid_holder_evidence_rejected(rows):
    with pytest.raises(ValueError):
        nav_digest(rows)


@pytest.mark.parametrize("rows", [
    [], [(A, "", DAY, ONE)] * 2, [(A, None, DAY, ONE)], [(A, "A", DAY, None)],
    [(A, "", date(2026, 9, 1), ONE)], [(A, "", "2026-08-31", ONE)],
])
def test_invalid_subclass_evidence_rejected(rows):
    with pytest.raises(ValueError):
        subclass_digest(rows)


def daily(subclass, day, nav, label="CLASSES - FIF"):
    return dict(CNPJ_FUNDO_CLASSE=A, ID_SUBCLASSE=subclass, DT_COMPTC=day.isoformat(),
                VL_PATRIM_LIQ=nav, TP_FUNDO_CLASSE=label)


def test_day_winner_then_last_non_null_then_sum():
    rows = [
        daily("", DAY, "100.00", "FI"), daily("", DAY, ""), daily("", EARLY, "35"),
        daily("A", DAY, "10", "FI"), daily("A", DAY, "8.01"), daily("A", EARLY, "13"),
        daily("B", DAY, "0"), daily("C", EARLY, ""),
    ]
    expected = {(A, ""): Observation(EARLY, Decimal(35)),
                (A, "A"): Observation(DAY, Decimal("8.01")), (A, "B"): Observation(DAY, Decimal(0))}
    assert preview._snapshot(rows, {A}) == preview._snapshot(reversed(rows), {A}) == expected
    assert preview._totals(expected) == {A: Decimal("43.01")}
    with pytest.raises(ValueError, match="ambiguous"):
        preview._snapshot(rows + [daily("A", DAY, "8.02")], {A})


def test_aggregate_exceptions_miss_the_three_revision_patterns():
    bank, stored, snapshot = {}, {}, {}
    patterns = ["blank"] * 3 + ["both"] + ["revised"] * 2
    for i, pattern in enumerate(patterns):
        holder = f"{i:014d}"
        bank[holder] = Exposure(1, Decimal("50.01"))
        if pattern in ("blank", "both"):
            stored[holder, ""] = Observation(EARLY, Decimal("40"))
        for subclass in (["A", "B"] if pattern == "both" else ["A"]):
            snapshot[holder, subclass] = Observation(DAY, Decimal("100"))
            stored[holder, subclass] = Observation(
                EARLY if pattern == "both" else DAY,
                Decimal("100") if pattern == "blank" else Decimal("99.99"),
            )
    for i, nav in enumerate([None, None, "-1", "0", "1", "2", "4", "5"]):
        holder = f"{100+i:014d}"
        bank[holder] = Exposure(1, Decimal("10"))
        if nav is not None:
            stored[holder, ""] = snapshot[holder, ""] = Observation(DAY, Decimal(nav))
    totals = preview._totals(stored)
    facts = {c: totals.get(c) for c in bank}
    summary, holders, subclasses = preview._report(bank, snapshot, stored, facts)
    assert summary["fact_categories"] == summary["daily_categories"] == summary["archive_categories"]
    assert summary["fact_nav_sha256"] == summary["stored_nav_sha256"] != summary["nav_sha256"]
    assert summary["stored_subclass_sha256"] != summary["subclass_sha256"]
    assert summary["holder_changes"] == {
        "extra_blank_only": 3, "extra_blank_and_changed_shared": 1,
        "changed_shared_only": 2, "unchanged": 8,
    }
    assert summary["key_changes"] == {
        "stored_only": 4, "value_changed": 2, "date_and_value_changed": 2, "unchanged": 9,
    }
    assert summary["daily_to_archive"] == summary["fact_to_archive"]
    assert summary["daily_to_archive"]["affected_gross_brl"] == Decimal("300.06")
    assert summary["daily_to_archive"]["before_minus_after_brl"] == Decimal("159.96")
    assert summary["daily_to_archive"]["changed_holders"] == 6
    assert summary["daily_to_archive"]["category_changes"] == 0
    assert summary["fact_to_daily"]["changed_holders"] == 0
    assert sum(row["archive_weight_pct"] is None for row in holders) == 4
    assert sum((row["archive_weight_pct"] or 0) > 100 for row in holders) == 4
    assert len(holders) == 14 and len(subclasses) == 17


def test_date_only_additions_and_one_sided_missing_values_are_explicit():
    bank = {A: Exposure(1, ONE), B: Exposure(1, ONE)}
    stored = {(B, ""): Observation(DAY, ONE)}
    snapshot = {(A, "x"): Observation(DAY, ONE), (B, ""): Observation(EARLY, ONE)}
    summary, holders, keys = preview._report(bank, snapshot, stored, {A: None, B: ONE})
    assert [key["change"] for key in keys] == ["archive_only", "date_changed"]
    assert holders[0]["daily_status"] == "missing" and holders[0]["change_from_fact_pp"] is None
    assert holders[1]["change_from_daily_pp"] == 0
    assert summary["fact_to_archive"]["changed_holders"] == 1
    assert summary["fact_to_archive"]["changed_with_both_navs"] == 0
    assert summary["fact_to_archive"]["before_minus_after_brl"] is None
    assert summary["fact_to_archive"]["max_abs_weight_change_pp"] is None


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    def pin(name, member, body):
        path = tmp_path / f"{name}.zip"
        with ZipFile(path, "w") as zf:
            zf.writestr(member, body)
            zf.writestr("cda_fi_PL_202608.csv", "must never be a denominator")
        digest = sha256(path.read_bytes()).hexdigest()
        for module in (preview, evidence):
            monkeypatch.setattr(module, name, digest)
        return path

    bank = pin("AUGUST_BANK_SHA256", preview.BANK_MEMBER,
               "CNPJ_FUNDO_CLASSE;DT_COMPTC;CNPJ_EMISSOR;VL_MERC_POS_FINAL\n"
               + f"{A};2026-08-31;{B};25.01\n" * 2 + f"{B};2026-08-31;{A};0.00\n")
    daily = pin("AUGUST_DAILY_SHA256", preview.DAILY_MEMBER,
                "CNPJ_FUNDO_CLASSE;DT_COMPTC;TP_FUNDO_CLASSE;ID_SUBCLASSE;VL_PATRIM_LIQ\n"
                f"{A};2026-08-31;CLASSES - FIF;X;100.00\n"
                f"{B};2026-08-31;CLASSES - FIF;;10.00\n")
    before = tmp_path / "daily.csv"
    before.write_text("cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n"
                      f"{A},,2026-08-28,100\n{A},X,2026-08-31,100\n")
    facts = tmp_path / "monthly.csv"
    facts.write_text(f"cnpj,pl\n{A},150\n{B},\n")
    registry = tmp_path / "etfs.csv"
    registry.write_text(f"cnpj\n{B}\n")
    monkeypatch.setattr(preview, "AUGUST_NAV_SHA256", nav_digest([
        (A, 2, Decimal("50.02"), Decimal(100)), (B, 1, Decimal(0), None),
    ]))
    monkeypatch.setattr(preview, "AUGUST_SUBCLASS_SHA256",
                        subclass_digest([(A, "X", DAY, Decimal(100))]))
    return dict(bank_archive=bank, daily_archive=daily, daily_before=before, facts_before=facts,
                etfs_before=registry, output=tmp_path / "new")


def test_cli_is_private_non_mutating_and_distinguishes_stale_facts(inputs, monkeypatch, capsys):
    original = {p: p.read_bytes() for p in inputs.values() if p.exists()}
    args = [item for k, v in inputs.items() for item in ("--" + k.replace("_", "-"), str(v))]
    monkeypatch.setattr(sys, "argv", ["preview", *args])
    preview.main()
    assert capsys.readouterr() == ("", "")
    output = inputs["output"]
    assert not output.stat().st_mode & 0o077
    report = json.loads((output / "summary.json").read_text())
    assert all(not path.stat().st_mode & 0o077 for path in output.iterdir())
    for name, digest in report["output_sha256"].items():
        assert sha256((output / name).read_bytes()).hexdigest() == digest
    for label, digest in report["export_sha256"].items():
        assert sha256(original[inputs[label]]).hexdigest() == digest
    assert report["bank_holders_in_etf_registry"] == 1
    assert report["issuers"] == 2 and report["lots"] == 3 and report["rejected_rows"] == 0
    assert report["fact_to_daily"]["changed_holders"] == 1
    assert report["daily_to_archive"]["max_abs_weight_change_pp"] == "25.01"
    with (output / "holders.csv").open() as f:
        first, second = csv.DictReader(f)
    assert first["archive_weight_pct"] == "50.02" and first["change_from_daily_pp"] == "25.01"
    assert first["fact_before_brl"] == "150" and first["daily_before_brl"] == "200"
    assert second["archive_weight_pct"] == "" and second["archive_status"] == "missing"
    with (output / "subclasses.csv").open() as f:
        old, shared = csv.DictReader(f)
    assert old["id_subclasse"] == "" and old["change"] == "stored_only"
    assert shared["change"] == "unchanged"
    with pytest.raises(FileExistsError):
        preview.main()
    assert all(path.read_bytes() == data for path, data in original.items())

    other = output.with_name("rerun")
    preview.preview(**(inputs | {"output": other}))
    for path in output.iterdir():
        assert path.read_bytes() == (other / path.name).read_bytes()


def test_no_export_never_claims_a_zero_difference(inputs):
    result = preview.preview(**(inputs | {"daily_before": None, "facts_before": None}))
    assert result["daily_to_archive"] is result["fact_to_archive"] is None
    assert result["holder_changes"] == {"unchecked": 2}
    assert result["daily_categories"] is result["fact_categories"] is None


@pytest.mark.parametrize("field", ["AUGUST_NAV_SHA256", "AUGUST_SUBCLASS_SHA256"])
def test_preview_does_not_repin_unexpected_results(inputs, field, monkeypatch):
    monkeypatch.setattr(preview, field, "0" * 64)
    with pytest.raises(ValueError, match="digests"):
        preview.preview(**inputs)
    assert not inputs["output"].exists()


@pytest.mark.parametrize("field,body", [
    ("daily_archive", "another edition"), ("bank_archive", "another edition"),
    ("daily_before", "cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n"),
    ("daily_before", f"cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n{A},,2026-09-01,1\n"),
    ("daily_before", "cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n" + f"{A},,2026-08-28,1\n"*2),
    ("daily_before", f"cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n{B},,2026-08-28,10\n"),
    ("daily_before", f"cnpj,id_subclasse,dt_comptc,vl_patrim_liq\n{A},=1,2026-08-28,10\n"),
    ("facts_before", f"cnpj,pl\n{A},NaN\n{B},100\n"), ("facts_before", f"cnpj,pl\n{A},100\n"),
    ("facts_before", f"cnpj,pl\n{A},1\n{A},1\n"), ("facts_before", f"cnpj,pl\n{A},1,2\n"),
    ("etfs_before", "cnpj\n"), ("etfs_before", "cnpj\ninvalid\n"),
])
def test_malformed_or_unpinned_inputs_produce_no_files(inputs, field, body):
    inputs[field].write_text(body)
    with pytest.raises(ValueError):
        preview.preview(**inputs)
    assert not inputs["output"].exists()


def full_inputs(inputs, monkeypatch):
    name = "AUGUST_DAILY_SHA256"
    path = inputs["daily_archive"]
    header = ("TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;"
              "VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST\n")
    with ZipFile(path, "w") as zf:
        zf.writestr(preview.DAILY_MEMBER, header +
                    f"CLASSES - FIF;{A};X;2026-08-27;100;2.1;95;1;2;5\n"
                    f"CLASSES - FIF;{A};X;2026-08-31;100;2.1;100;2;2;5\n"
                    f"CLASSES - FIF;{B};;2026-08-31;100;2.1;10;1;2;5\n")
    for module in (preview, evidence):
        monkeypatch.setattr(module, name, sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(preview, "AUGUST_NAV_SHA256", nav_digest([
        (A, 2, Decimal("50.02"), Decimal(100)), (B, 1, Decimal(0), None),
    ]))
    monkeypatch.setattr(preview, "AUGUST_SUBCLASS_SHA256",
                        subclass_digest([(A, "X", DAY, Decimal(100))]))
    month = path.with_name("month.csv")
    month.write_text(preview._MONTH_HEADER + "\n" +
                     f"{A},2026-08-28,,CLASSES - FIF,100,2.1,100,1,2,5,X\n"
                     f"{A},2026-08-31,X,CLASSES - FIF,100,2.1,100,1.99,2,5,\n"
                     f"{B},2026-08-31,,CLASSES - FIF,100.00,2.100,10.00,1,2,5,\n")
    return month


def test_whole_month_shows_earlier_days_raw_labels_and_flow_only_changes(inputs, monkeypatch):
    month = full_inputs(inputs, monkeypatch)
    report = preview.preview(**inputs, month_before=month)
    assert report["daily_changes"] == dict(
        keys={"stored_only": 1, "archive_only": 1, "value_changed": 1, "unchanged": 1},
        missing_whole_funds=0, missing_whole_dates=1)
    assert report["stored_keys"] == 2  # ETF row compared only in whole-month coverage
    file = inputs["output"] / "daily_changes.csv"
    assert report["output_sha256"][file.name] == sha256(file.read_bytes()).hexdigest()
    assert not file.stat().st_mode & 0o077
    with file.open() as f:
        added, removed, changed = csv.DictReader(f)
    assert added["archive_vl_patrim_liq"] == "95" and added["change"] == "archive_only"
    assert removed["id_subclasse"] == "" and removed["stored_raw_id_subclasse"] == "X"
    assert changed["changed_fields"] == "captc_dia" and changed["stored_captc_dia"] == "1.99"
    assert changed["stored_vl_patrim_liq"] == changed["archive_vl_patrim_liq"]


@pytest.mark.parametrize("change", ["mismatch", "duplicate", "unsorted", "bad_amount", "bad_label", "empty"])
def test_whole_month_requires_valid_consistent_evidence(inputs, monkeypatch, change):
    month = full_inputs(inputs, monkeypatch)
    head, first, second, third = month.read_text().splitlines(keepends=True)
    data = {
        "mismatch": head + second + third,
        "duplicate": head + first * 2 + second + third,
        "unsorted": head + second + first + third,
        "bad_amount": head + first + second.replace("1.99", "NaN") + third,
        "bad_label": head + first.replace(",5,X", ",5,=1") + second + third,
        "empty": head,
    }[change]
    month.write_text(data)
    with pytest.raises(ValueError):
        preview.preview(**inputs, month_before=month)
    assert not inputs["output"].exists()
