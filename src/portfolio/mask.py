"""Masking of the holder's personal data, applied at read time.

The statement reader builds one ``Masker`` from the holder fields (name, CPF or
a person-like CNPJ, account number), scrubs every string cell with it, and then
drops it. What leaves the reader is a ``MaskedHolder`` that carries only the
fixed tokens below: the originals never reach the engine, a log line, an
exception message or the output JSON.

A ``Masker`` holds the originals inside compiled patterns, so it is never
stored on a returned object and its ``repr`` says nothing about them.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

TOKEN_TITULAR = "[TITULAR]"
TOKEN_CPF = "[CPF]"
TOKEN_CNPJ_TITULAR = "[CNPJ_TITULAR]"
TOKEN_CONTA = "[CONTA]"
TOKEN_ENDERECO = "[ENDERECO]"

# Any formatted CPF anywhere in a string cell is masked even when it is not
# the holder's: a statement has no reason to print a person's CPF in a line.
_FORMATTED_CPF = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")


# A per-process random salt: fingerprints compare holders and accounts across the
# statements read in ONE run (multi-titular and duplicate-account checks) and
# mean nothing outside it. They are never written to the output.
_SALT = secrets.token_bytes(16)


def _fingerprint(kind: str, value: str | None) -> str | None:
    if not value:
        return None
    norm = re.sub(r"\s+", " ", _strip_accents(value)).strip().upper() if kind == "titular" else _digits(value) or value
    return hashlib.sha256(_SALT + kind.encode() + norm.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class MaskedHolder:
    """The holder as the engine sees it: tokens, or None when the field was empty."""

    titular: str | None
    cpf: str | None
    conta: str | None
    # Salted one-way fingerprints, in-process only; excluded from repr and as_dict.
    titular_fp: str | None = field(default=None, repr=False, compare=False)
    conta_fp: str | None = field(default=None, repr=False, compare=False)

    def as_dict(self) -> dict[str, str | None]:
        return {"titular": self.titular, "cpf": self.cpf, "conta": self.conta}


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _digit_pattern(digits: str) -> re.Pattern[str]:
    # The same digits with any punctuation or spacing between them.
    body = r"[\s./-]?".join(re.escape(d) for d in digits)
    return re.compile(rf"(?<!\d){body}(?!\d)")


# Each base letter -> the precomposed Latin letters that read as it once accents are stripped
# ("e" -> "eéêèë..."), so an address part matches whichever side, cover or line, carries the accents.
_ACCENTED: dict[str, str] = {}
for _cp in range(0xA0, 0x250):  # Latin-1 Supplement to Latin Extended-B, ordinals º ª included
    _ch = chr(_cp)
    _base = _strip_accents(_ch)
    if len(_base) == 1 and _base != _ch:
        _ACCENTED[_base] = _ACCENTED.get(_base, _base) + _ch


def _accent_insensitive(word: str) -> str:
    """A regex for ``word`` that ignores accents in both directions (precomposed or combining)."""
    out = []
    for ch in _strip_accents(word):
        chars = {c for k in {ch.lower(), ch.upper()} for c in _ACCENTED.get(k, k)}
        body = re.escape(ch) if len(chars) == 1 else "[" + "".join(sorted(re.escape(c) for c in chars)) + "]"
        out.append(body + r"[\u0300-\u036f]*" if ch.isalpha() else body)
    return "".join(out)


def _address_pattern(part: str) -> re.Pattern[str] | None:
    words = part.split()
    if not words:
        return None
    return re.compile(r"\s+".join(_accent_insensitive(word) for word in words), re.IGNORECASE)


def _phrase_patterns(phrase: str) -> list[re.Pattern[str]]:
    out = []
    for variant in {phrase, _strip_accents(phrase)}:
        words = variant.split()
        if words:
            out.append(re.compile(r"\s+".join(re.escape(word) for word in words), re.IGNORECASE))
    return out


def edit_distance(a: str, b: str) -> int:
    """Edit distance (insert, delete, substitute)."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


class Masker:
    """Scrubs the holder's originals from text. Transient: never store one."""

    __slots__ = ("_patterns", "_holder", "_ocr_name_words")

    def __init__(
        self,
        titular: object = None,
        cpf: object = None,
        conta: object = None,
        *,
        address_parts: Iterable[str] = (),
        fuzzy_name: bool = False,
    ):
        patterns: list[tuple[re.Pattern[str], str]] = []
        for part in sorted({part for part in address_parts if part}, key=len, reverse=True):
            # The literal phrase patterns stay, so the accent-insensitive one only adds matches.
            patterns.extend((pattern, TOKEN_ENDERECO) for pattern in _phrase_patterns(part))
            pattern = _address_pattern(part)
            if pattern is not None:
                patterns.append((pattern, TOKEN_ENDERECO))
        tit = _clean(titular)
        cpf_s = _clean(cpf)
        conta_s = _clean(conta)
        cpf_token = None
        if cpf_s:
            d = _digits(cpf_s)
            # A 14-digit value in the CPF field is a person-like holder's CNPJ.
            cpf_token = TOKEN_CNPJ_TITULAR if len(d) == 14 else TOKEN_CPF
            if d:
                patterns.append((_digit_pattern(d), cpf_token))
            patterns.append((re.compile(re.escape(cpf_s)), cpf_token))
        if conta_s:
            d = _digits(conta_s)
            if len(d) >= 3:
                patterns.append((_digit_pattern(d), TOKEN_CONTA))
            patterns.append((re.compile(re.escape(conta_s), re.IGNORECASE), TOKEN_CONTA))
        if tit:
            # As for address parts: the literal patterns stay, and the accent-insensitive one
            # masks the name whichever side, holder field or line, carries the accents (#1361).
            patterns.extend((p, TOKEN_TITULAR) for p in _phrase_patterns(tit))
            name_pattern = _address_pattern(tit)
            if name_pattern is not None:
                patterns.append((name_pattern, TOKEN_TITULAR))
        patterns.append((_FORMATTED_CPF, TOKEN_CPF))
        self._patterns = patterns
        self._ocr_name_words = [_strip_accents(word).upper() for word in tit.split()] if tit and fuzzy_name else []
        self._holder = MaskedHolder(
            titular=TOKEN_TITULAR if tit else None,
            cpf=cpf_token,
            conta=TOKEN_CONTA if conta_s else None,
            titular_fp=_fingerprint("titular", tit),
            conta_fp=_fingerprint("conta", conta_s),
        )

    def __repr__(self) -> str:  # never print the originals
        return "Masker(<redacted>)"

    __str__ = __repr__

    @property
    def holder(self) -> MaskedHolder:
        return self._holder

    def scrub(self, value: object) -> object:
        """Mask a cell. Strings are scrubbed; other types pass through unchanged."""
        if not isinstance(value, str):
            return value
        out = value
        for pattern, token in self._patterns:
            out = pattern.sub(token, out)
        return self._scrub_ocr_name(out) if self._ocr_name_words else out

    def _scrub_ocr_name(self, s: str) -> str:
        """Two or more consecutive words that read as consecutive holder-name words, each at most one
        letter off (exactly, for words under four letters), with at least one long word: '[TITULAR]'."""
        words = self._ocr_name_words
        toks = list(re.finditer(r"\S+", s))
        norm = [_strip_accents(m.group()).upper().strip(".,;:") for m in toks]

        def close(a: str, b: str) -> bool:
            return a == b or (len(b) >= 4 and abs(len(a) - len(b)) <= 1 and edit_distance(a, b) <= 1)

        spans: list[tuple[int, int]] = []
        i = 0
        while i < len(toks):
            best = 0
            for j in range(len(words)):
                k = 0
                while i + k < len(toks) and j + k < len(words) and close(norm[i + k], words[j + k]):
                    k += 1
                if k >= 2 and any(len(words[j + q]) >= 4 for q in range(k)):
                    best = max(best, k)
            if best:
                spans.append((toks[i].start(), toks[i + best - 1].end()))
                i += best
            else:
                i += 1
        for a, b in reversed(spans):
            s = s[:a] + TOKEN_TITULAR + s[b:]
        return s


def _clean(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = str(value).strip()
    return s or None
