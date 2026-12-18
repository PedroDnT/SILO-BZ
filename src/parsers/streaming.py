"""Streaming ZIP and CSV parsing and bounded row batches."""

from __future__ import annotations

import codecs
import csv
import io
import sys
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, BinaryIO, Dict, Iterable, Iterator, Optional, Union

# Parser metadata for a quote-none row whose field count differs from the header.
RAGGED_ROW = "_ragged_row"

_CP1252_C1_CODEC_NAME = "cp1252-c1"
_CP1252_C1_BYTES: Dict[int, str] = {
    0x81: "\u0081",
    0x8D: "\u008d",
    0x8F: "\u008f",
    0x90: "\u0090",
    0x9D: "\u009d",
}


def _build_cp1252_c1_table() -> str:
    chars = []
    for byte_val in range(256):
        if byte_val in _CP1252_C1_BYTES:
            chars.append(_CP1252_C1_BYTES[byte_val])
        else:
            chars.append(bytes([byte_val]).decode("cp1252"))
    return "".join(chars)


_DECODING_TABLE = _build_cp1252_c1_table()
_ENCODING_TABLE = codecs.charmap_build(_DECODING_TABLE)
_REGISTERED = False


class _Cp1252C1Codec(codecs.Codec):
    def encode(self, input: str, errors: str = "strict") -> tuple[bytes, int]:
        return codecs.charmap_encode(input, errors, _ENCODING_TABLE)

    def decode(self, input: bytes, errors: str = "strict") -> tuple[str, int]:
        return codecs.charmap_decode(input, errors, _DECODING_TABLE)


class _Cp1252C1IncrementalEncoder(codecs.IncrementalEncoder):
    def encode(self, input: str, final: bool = False) -> bytes:
        return codecs.charmap_encode(input, self.errors, _ENCODING_TABLE)[0]


class _Cp1252C1IncrementalDecoder(codecs.IncrementalDecoder):
    def decode(self, input: bytes, final: bool = False) -> str:
        return codecs.charmap_decode(input, self.errors, _DECODING_TABLE)[0]


class _Cp1252C1StreamWriter(_Cp1252C1Codec, codecs.StreamWriter):
    pass


class _Cp1252C1StreamReader(_Cp1252C1Codec, codecs.StreamReader):
    pass


def _search_cp1252_c1(name: str) -> Optional[codecs.CodecInfo]:
    normalized = name.lower().replace("_", "-")
    if normalized in (_CP1252_C1_CODEC_NAME,):
        return codecs.CodecInfo(
            name=_CP1252_C1_CODEC_NAME,
            encode=_Cp1252C1Codec().encode,
            decode=_Cp1252C1Codec().decode,
            incrementalencoder=_Cp1252C1IncrementalEncoder,
            incrementaldecoder=_Cp1252C1IncrementalDecoder,
            streamreader=_Cp1252C1StreamReader,
            streamwriter=_Cp1252C1StreamWriter,
        )
    return None


def register_cp1252_c1_codec() -> str:
    """Register the strict cp1252-c1 codec if not already registered."""
    global _REGISTERED
    if not _REGISTERED:
        codecs.register(_search_cp1252_c1)
        _REGISTERED = True
    return _CP1252_C1_CODEC_NAME


def resolve_strict_encoding(encoding: str) -> str:
    """Return the codec name to use for strict decoding."""
    normalized = encoding.lower().replace("_", "-")
    if normalized in ("cp1252", "windows-1252", "cp1252-c1"):
        return register_cp1252_c1_codec()
    return encoding


def strict_decode(data: bytes, encoding: str = "cp1252") -> str:
    """Strictly decode bytes, mapping undefined cp1252 bytes to C1 controls."""
    codec_name = resolve_strict_encoding(encoding)
    return data.decode(codec_name, errors="strict")


def _raise_csv_field_limit() -> None:
    try:
        csv.field_size_limit(sys.maxsize)
    except OverflowError:
        csv.field_size_limit(2**31 - 1)


def iter_csv_rows(
    text_stream: Iterable[str],
    *,
    separator: str = ";",
    quote_none: bool = False,
    composite_file_key: Optional[str] = None,
    flag_ragged: bool = False,
) -> Iterator[Dict[str, Any]]:
    """Parse decoded CSV lines with the shared header and row policies.

    A row whose field count differs from the header's is marked with
    ``RAGGED_ROW`` under ``quote_none``, and also under default quoting when
    the caller opts in with ``flag_ragged``: DictReader fills a short row's
    missing fields with None, which reads like empty cells, and drops a long
    row's surplus fields, so without the flag a shifted row looks whole.
    """
    _raise_csv_field_limit()
    reader = csv.DictReader(
        text_stream,
        delimiter=separator,
        quoting=csv.QUOTE_NONE if quote_none else csv.QUOTE_MINIMAL,
    )
    if quote_none:
        # A duplicate would overwrite the first value in DictReader or when
        # folding case and whitespace downstream.
        headers = Counter(h.strip().upper() for h in (reader.fieldnames or []))
        repeated = sorted(h for h, count in headers.items() if h and count > 1)
        if repeated:
            raise ValueError(f"CSV header repeats column(s) {repeated}")

    for row in reader:
        cleaned: Dict[str, Any] = {
            k.strip(): (v.strip() if v else None)
            for k, v in row.items()
            if k
        }
        # DictReader uses a None key for surplus fields and fills missing
        # fields with None. A present, blank field is not a missing field.
        if (quote_none or flag_ragged) and (None in row or any(v is None for v in row.values())):
            cleaned[RAGGED_ROW] = True
        if cleaned:
            if composite_file_key is not None:
                cleaned["composite_file_key"] = composite_file_key
            yield cleaned


def iter_csv_stream(
    binary_stream: BinaryIO,
    *,
    encoding: str = "cp1252",
    separator: str = ";",
    quote_none: bool = False,
    composite_file_key: Optional[str] = None,
    flag_ragged: bool = False,
) -> Iterator[Dict[str, Any]]:
    """Stream CSV rows from a binary stream without loading it all into memory."""
    codec_name = resolve_strict_encoding(encoding)
    text_stream = io.TextIOWrapper(
        binary_stream, encoding=codec_name, errors="strict", newline=""
    )
    try:
        yield from iter_csv_rows(
            text_stream,
            separator=separator,
            quote_none=quote_none,
            composite_file_key=composite_file_key,
            flag_ragged=flag_ragged,
        )
    finally:
        # Detach so closing the TextIOWrapper does not unexpectedly close caller's stream.
        text_stream.detach()


def iter_zip_csv_rows(
    zip_source: Union[bytes, bytearray, str, Path, BinaryIO],
    member_name: str,
    *,
    zip_name: Optional[str] = None,
    encoding: str = "cp1252",
    separator: str = ";",
    quote_none: bool = False,
    include_composite_key: bool = False,
    flag_ragged: bool = False,
) -> Iterator[Dict[str, Any]]:
    """Stream rows from a single CSV member inside a ZIP archive."""
    if isinstance(zip_source, (bytes, bytearray)):
        file_obj: Union[BinaryIO, str, Path] = io.BytesIO(zip_source)
        resolved_zip_name = zip_name or "archive.zip"
    elif isinstance(zip_source, (str, Path)):
        file_obj = zip_source
        resolved_zip_name = zip_name or Path(zip_source).name
    else:
        file_obj = zip_source
        resolved_zip_name = zip_name or getattr(zip_source, "name", "archive.zip")

    composite_key = (
        f"{resolved_zip_name}__{member_name}" if include_composite_key else None
    )

    with zipfile.ZipFile(file_obj) as zf:
        with zf.open(member_name, "r") as member_stream:
            yield from iter_csv_stream(
                member_stream,
                encoding=encoding,
                separator=separator,
                quote_none=quote_none,
                composite_file_key=composite_key,
                flag_ragged=flag_ragged,
            )


def batched(rows: Iterable[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    """Yield lists of rows in source order, including the final partial batch."""
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
