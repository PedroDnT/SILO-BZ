import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.pipeline import filing_prose_ocr as ocr


def tsv(rows):
    return ("\t".join(ocr.TSV_HEADER) + "\n" + "\n".join("\t".join(map(str, r)) for r in rows)).encode()


PAGE = [1, 1, 0, 0, 0, 0, 0, 0, 100, 200, -1, ""]
WORD = [5, 1, 1, 1, 1, 1, 1, 2, 10, 15, 95.0, "Não"]


def test_tsv_spans_box_and_confidence():
    second = [5, 1, 1, 1, 1, 2, 12, 2, 12, 15, 63.5, "houve"]
    third = [5, 1, 1, 1, 2, 1, 1, 17, 14, 15, 0.0, "voto."]
    text, words, size = ocr.tsv_text(tsv([PAGE, WORD, second, third]))
    assert text == "Não houve\nvoto." and size == (100, 200)
    assert [text[word["start"]:word["end"]] for word in words] == ["Não", "houve", "voto."]
    assert words[1]["left"] == 12 and words[1]["confidence"] == 63.5
    assert words[2]["confidence"] == 0.0  # preserve low-confidence evidence


def test_no_words_is_distinct_from_an_invalid_page():
    assert ocr.tsv_text(tsv([PAGE])) == ("", [], (100, 200))
    with pytest.raises(ValueError, match="missing page geometry"):
        ocr.tsv_text(tsv([]))
    with pytest.raises(ValueError, match="header"):
        ocr.tsv_text(b"bad\n")


@pytest.mark.parametrize("field,bad", [(6, -2), (7, 202), (8, 300), (10, "nan"), (10, -1)])
def test_invalid_engine_data_is_rejected(field, bad):
    word = list(WORD)
    word[field] = bad
    with pytest.raises(ValueError, match="geometry"):
        ocr.tsv_text(tsv([PAGE, word]))


def test_only_empty_pages_are_rendered_and_cached(tmp_path, monkeypatch):
    docs = []
    for i, body in enumerate((b"one", b"two"), 1):
        pdf = tmp_path / f"{i}.pdf"
        pdf.write_bytes(body)
        docs.append({"id": i, "path": str(pdf), "sha256": ocr.sha(body), "type": "assembly"})
    manifest = tmp_path / "sample.json"
    manifest.write_text(json.dumps(docs))
    output = tmp_path / "snapshot.json"
    offline_model = tmp_path / "input.traineddata"
    offline_model.write_bytes(b"pinned model")
    monkeypatch.setattr(ocr, "TESSDATA_SHA256", ocr.sha(offline_model.read_bytes()))
    calls = []

    def command(args, **kwargs):
        calls.append(args)
        if len(args) == 2:
            data = b"fixture version"
        elif args[0] == "pdftotext":
            data = b"native\f \n\f" if args[-2].endswith("1.pdf") else b"native only\f"
        elif args[0] == "pdftoppm":
            assert args[args.index("-f") + 1] == "2"
            Path(args[-1] + ".png").write_bytes(b"rendered image")
            data = b""
        else:
            assert args[0] == "tesseract" and args[args.index("-l") + 1] == "por"
            data = tsv([PAGE, WORD])
        return SimpleNamespace(stdout=data, stderr=b"")

    monkeypatch.setattr(ocr, "command", command)
    receipt = ocr.freeze(manifest, output, offline_model)
    data = json.loads(receipt.read_bytes())
    assert data["documents"][docs[1]["sha256"]] == {}
    evidence = data["documents"][docs[0]["sha256"]]["2"]
    assert evidence["page"] == 2 and evidence["status"] == "text" and evidence["text"] == "Não"
    assert ocr.sha((tmp_path / evidence["image_path"]).read_bytes()) == evidence["image_sha256"]
    assert ocr.freeze(manifest, output, offline_model) == receipt
    assert sum(a[0] == "tesseract" and len(a) > 2 for a in calls) == 1
    (tmp_path / evidence["tsv_path"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="cache content hash"):
        ocr.freeze(manifest, output, offline_model)


def test_model_hash_mismatch_never_publishes(tmp_path):
    model = tmp_path / "wrong.traineddata"
    model.write_bytes(b"wrong bytes")
    with pytest.raises(ValueError, match="SHA-256"):
        ocr.ensure_model(tmp_path / "cache", model)
    assert not (tmp_path / "cache" / "por.traineddata").exists()
