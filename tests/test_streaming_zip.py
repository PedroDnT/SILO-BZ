"""Unit tests for streaming ZIP member parsing and strict cp1252 C1 decoding."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from src.parsers.streaming import (
    RAGGED_ROW,
    iter_csv_stream,
    iter_zip_csv_rows,
    register_cp1252_c1_codec,
    strict_decode,
)


class TestStrictCp1252C1Codec:
    @pytest.mark.parametrize(
        ("byte_val", "expected_char"),
        [
            (0x81, "\u0081"),
            (0x8D, "\u008d"),
            (0x8F, "\u008f"),
            (0x90, "\u0090"),
            (0x9D, "\u009d"),
        ],
    )
    def test_undefined_cp1252_bytes_map_to_c1_controls(
        self, byte_val: int, expected_char: str
    ) -> None:
        codec_name = register_cp1252_c1_codec()
        raw = bytes([byte_val])
        decoded = strict_decode(raw, "cp1252")
        assert decoded == expected_char
        assert "\ufffd" not in decoded
        assert raw.decode(codec_name, errors="strict") == expected_char

    def test_standard_cp1252_characters_preserved(self) -> None:
        raw = "Ação €100".encode("cp1252")
        assert strict_decode(raw, "cp1252") == "Ação €100"

    def test_utf8_strict_raises_on_invalid_bytes(self) -> None:
        with pytest.raises(UnicodeDecodeError):
            strict_decode(b"\xff\xfe\x81", "utf-8")

    def test_latin1_strict_decodes(self) -> None:
        assert strict_decode(b"\xe7\x81", "latin-1") == "ç\u0081"


class TestIterCsvStream:
    def test_streams_cp1252_c1_rows_and_cleans_fields(self) -> None:
        raw = (
            b"COL_A;COL_B\r\n"
            b"val1; \x81\x8d\x8f\x90\x9d \r\n"
            b"val2;\r\n"
        )
        rows = list(iter_csv_stream(io.BytesIO(raw), encoding="cp1252", separator=";"))
        assert rows == [
            {"COL_A": "val1", "COL_B": "\u0081\u008d\u008f\u0090\u009d"},
            {"COL_A": "val2", "COL_B": None},
        ]

    def test_quote_none_literal_quotes_and_ragged_row(self) -> None:
        raw = (
            b"ID;NAME\n"
            b'1;CREDIT SUISSE "S" FIA\n'
            b"2\n"
        )
        rows = list(
            iter_csv_stream(io.BytesIO(raw), encoding="utf-8", separator=";", quote_none=True)
        )
        assert rows[0] == {"ID": "1", "NAME": 'CREDIT SUISSE "S" FIA'}
        assert rows[1]["ID"] == "2"
        assert rows[1]["NAME"] is None
        assert rows[1][RAGGED_ROW] is True

    def test_quote_none_duplicate_header_raises(self) -> None:
        raw = b"ID;id\n1;2\n"
        with pytest.raises(ValueError, match="repeats column"):
            list(
                iter_csv_stream(
                    io.BytesIO(raw), encoding="utf-8", separator=";", quote_none=True
                )
            )


class TestIterZipCsvRows:
    def _build_zip(self, member_name: str, payload: bytes) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(member_name, payload)
        return buf.getvalue()

    def test_streams_zip_member_with_composite_key(self, tmp_path: Path) -> None:
        zip_bytes = self._build_zip(
            "cad_fi.csv",
            b"CNPJ;NOME\n00.000.000/0001-91;Fundo \x81Teste\n",
        )
        zip_path = tmp_path / "inf_diario_fi_202601.zip"
        zip_path.write_bytes(zip_bytes)

        rows = list(
            iter_zip_csv_rows(
                zip_path,
                "cad_fi.csv",
                encoding="cp1252",
                include_composite_key=True,
            )
        )
        assert rows == [
            {
                "CNPJ": "00.000.000/0001-91",
                "NOME": "Fundo \u0081Teste",
                "composite_file_key": "inf_diario_fi_202601.zip__cad_fi.csv",
            }
        ]

    def test_zip_member_utf8_strict_raises_on_invalid_bytes(self) -> None:
        zip_bytes = self._build_zip("bad.csv", b"A;B\n1;\xff\xfe\n")
        with pytest.raises(UnicodeDecodeError):
            list(iter_zip_csv_rows(zip_bytes, "bad.csv", encoding="utf-8"))
