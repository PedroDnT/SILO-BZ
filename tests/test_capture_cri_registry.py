import hashlib
import io
import json
from datetime import datetime
from zipfile import ZipFile

import httpx
import pytest

from src.pipeline import capture_cri_registry as cap


def zipped(year=2026, include_parties=True):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr(f"inf_mensal_cri_classe_{year}.csv",
                         "CNPJ_Emissora;Codigo_Identificacao_Certificado;Data_Referencia;Versao;Classe;"
                         "Numero_Serie;Codigo_CETIP;Codigo_ISIN\n;;;;;;;\n")
        if include_parties:
            archive.writestr(f"inf_mensal_cri_cedente_devedor_{year}.csv",
                             "CNPJ_Emissora;Codigo_Identificacao_Certificado;Data_Referencia;"
                             "Versao;Tipo;CNPJ;Percentual\n;;;;;;\n")
    return buf.getvalue()


def transport(data, status=200, headers=None):
    def serve(request):
        assert request.headers["accept-encoding"] == "identity"
        assert str(request.url).endswith("/inf_mensal_cri_2026.zip")
        return httpx.Response(status, content=data, headers=headers)

    return httpx.Client(transport=httpx.MockTransport(serve))


def test_registry_capture_receipt_and_repeated_download(tmp_path):
    body = zipped()
    with transport(body) as client:
        receipt = cap.capture(2026, tmp_path, client)
        second = cap.capture(2026, tmp_path, client)
    path, row = cap.read_registry_receipt(receipt)
    assert path.read_bytes() == body
    assert row["archive_sha256"] == hashlib.sha256(body).hexdigest()
    assert row["source_url"].startswith("https://dados.cvm.gov.br/dados/")
    assert row["byte_length"] == len(body)
    assert datetime.fromisoformat(row["observed_at"]).utcoffset() is not None
    assert cap.read_registry_receipt(second)[0] == path
    assert list((tmp_path / "archives").iterdir()) == [path]


@pytest.mark.parametrize("status,headers,error", [
    (404, {}, httpx.HTTPStatusError),
    (206, {}, ValueError),
    (200, {"content-encoding": "br"}, ValueError),
])
def test_rejects_failed_partial_or_encoded_response(tmp_path, status, headers, error):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        status, headers=headers, stream=httpx.ByteStream(b"partial")
    ))) as client, pytest.raises(error):
        cap.capture(2026, tmp_path, client)
    assert not list(tmp_path.rglob("*.json"))
    assert not list(tmp_path.rglob("*.zip"))


def test_bounds_stream_even_without_length(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "MAX_ARCHIVE_BYTES", 16)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
        200, stream=httpx.ByteStream(b"x" * 17)
    ))) as client, pytest.raises(ValueError, match="size limit"):
        cap.capture(2026, tmp_path, client)
    assert not list(tmp_path.rglob("*.zip"))


def test_rejects_wrong_member(tmp_path):
    with transport(zipped(2025)) as client, pytest.raises(ValueError, match="registry member"):
        cap.capture(2026, tmp_path, client)


@pytest.mark.parametrize("key,value", [
    ("source_url", "https://example.com/"), ("year", 2025), ("zip_path", "../path"),
    ("observed_at", "2026-12-06"), ("archive_sha256", ""),
])
def test_rejects_malformed_receipt(tmp_path, key, value):
    with transport(zipped()) as client:
        receipt = cap.capture(2026, tmp_path, client)
    row = json.loads(receipt.read_bytes())
    row[key] = value
    replacement = cap.store_content(tmp_path, json.dumps(row).encode(), ".json")
    with pytest.raises(ValueError):
        cap.read_registry_receipt(replacement)


def test_damaged_existing_archive_is_not_reused(tmp_path):
    with transport(zipped()) as client:
        receipt = cap.capture(2026, tmp_path, client)
        archive, _ = cap.read_registry_receipt(receipt)
        archive.write_bytes(b"corrupt")
        with pytest.raises(OSError, match="corrupt"):
            cap.capture(2026, tmp_path, client)
    with pytest.raises(ValueError, match="length"):
        cap.read_registry_receipt(receipt)


def test_registry_receipt_requires_readable_party_member(tmp_path):
    with transport(zipped(include_parties=False)) as client, pytest.raises(ValueError, match="party member"):
        cap.capture(2026, tmp_path, client)
    assert not list(tmp_path.rglob("*.json"))
