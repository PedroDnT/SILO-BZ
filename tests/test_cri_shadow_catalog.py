from datetime import date

import pytest

from src.pipeline import cri_shadow_catalog as C

ISIN = "BRRBRACIR168"
SECOND = "BROSECCRI0A0"
DAY = date(2026, 9, 22)
AT = "2026-09-22T16:01:00-03:00"


def row(fid, *, day="22/09/2026", version=1, source_id=None):
    return {"id": fid, "versao": version, "dataEntrega": f"{day} 15:49", "idFundo": source_id}


class Fetcher:
    min_interval = 0

    def __init__(self, returns):
        self.returns = returns
        self.calls = []

    async def search(self, *, day, certificados, tipo_fundo, id_fundo):
        assert certificados and tipo_fundo == 5
        self.calls.append((id_fundo, day))
        return self.returns[(id_fundo, day)]


async def catalog(tmp_path, monkeypatch, codes=(ISIN,)):
    async def lookup(_, params):
        if params["term"] == SECOND:
            return {"results": [], "more": False}
        return {"results": [{"id": 17, "text": f"cert {params['term']}"}], "more": False}

    monkeypatch.setattr(C, "fetch_catalog", lookup)
    return await C.freeze_catalog(codes, tmp_path / "catalog", Fetcher({}))


@pytest.mark.asyncio
async def test_exact_membership_needs_only_document_id_and_official_scope(tmp_path, monkeypatch):
    path = await catalog(tmp_path, monkeypatch, [ISIN, SECOND])
    fetcher = Fetcher({(17, DAY): [row(101), row(102)], (C.NEGATIVE_CONTROL_ID, DAY): []})
    raw = [row(101), row(102), row(103)]
    proof = await C.enrich_docket(path, DAY, raw, tmp_path / "result", fetcher,
                                  docket_observed_at=AT, selected_ids=[102, 103])
    output = C.verified(proof)
    assert output["complete"] and output["coverage"][SECOND]["status"] == "unresolved_catalog"
    assert output["selected_ids"] == [102, 103]
    link, = output["links"]
    assert link["fnet_id"] == 102 and link["isin"] == ISIN and link["method"] == "day_filter"
    assert link["observed_at"] >= output["catalog_frozen_at"]
    assert C.instant(link["observed_at"]) >= C.instant(link["register_observed_at"])
    receipt = C.verified(proof.parent / "register-queries" / (link["register_receipt_sha256"] + ".json"))
    assert receipt["rows"] == [row(101), row(102)]


@pytest.mark.asyncio
async def test_ignored_delivery_day_uses_controlled_full_history(tmp_path, monkeypatch):
    path = await catalog(tmp_path, monkeypatch)
    invalid_day = [row(15, day="10/09/2026"), row(16)]
    fetcher = Fetcher({(17, DAY): invalid_day, (17, None): invalid_day, (C.NEGATIVE_CONTROL_ID, DAY): [],
                       (C.NEGATIVE_CONTROL_ID, None): []})
    out = C.verified(await C.enrich_docket(path, DAY, [row(16), row(17)], tmp_path, fetcher, docket_observed_at=AT))
    assert [(link["fnet_id"], link["method"]) for link in out["links"]] == [(16, "full_history")]
    assert out["complete"]


@pytest.mark.asyncio
async def test_ignored_id_filter_cannot_attach_global_docket_to_every_certificate(tmp_path, monkeypatch):
    path = await catalog(tmp_path, monkeypatch)
    fetcher = Fetcher({(C.NEGATIVE_CONTROL_ID, DAY): [row(101)], (C.NEGATIVE_CONTROL_ID, None): [row(101)]})
    out = C.verified(await C.enrich_docket(path, DAY, [row(101)], tmp_path, fetcher, docket_observed_at=AT))
    assert not out["complete"] and not out["links"]


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [row(101, version=2), row(102), row(101, source_id=200),
                                 {**row(101), "descricaoFundo": f"Different issue {SECOND}"}])
async def test_conflict_between_official_scopes_abstains(tmp_path, monkeypatch, bad):
    path = await catalog(tmp_path, monkeypatch)
    fetcher = Fetcher({(C.NEGATIVE_CONTROL_ID, DAY): [], (C.NEGATIVE_CONTROL_ID, None): [],
                       (17, DAY): [bad], (17, None): [bad]})
    out = C.verified(await C.enrich_docket(path, DAY, [row(101)], tmp_path, fetcher, docket_observed_at=AT))
    assert out["coverage"][ISIN]["status"] == "unverified_register"
    assert not out["complete"] and not out["links"]


@pytest.mark.asyncio
async def test_empty_selection_emits_receipt_without_queries(tmp_path, monkeypatch):
    path = await catalog(tmp_path, monkeypatch)
    fetcher = Fetcher({})
    out = C.verified(await C.enrich_docket(path, DAY, [row(100)], tmp_path, fetcher,
                                           docket_observed_at=AT, selected_ids=[]))
    assert out["docket_count"] == 1 and out["links"] == [] and out["complete"]
    assert fetcher.calls == [] and out["controls"] == {}


@pytest.mark.asyncio
async def test_invalid_isin_and_corrupt_source_receipt_fail_loudly(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="checksum"):
        await C.freeze_catalog(["BRRBRACIR167"], tmp_path, Fetcher({}))
    path = await catalog(tmp_path, monkeypatch)
    source = next((path.parent / "catalog-queries").glob("*.json"))
    source.write_text("{}")
    with pytest.raises(ValueError, match="mismatch"):
        C.read_mappings(path)
