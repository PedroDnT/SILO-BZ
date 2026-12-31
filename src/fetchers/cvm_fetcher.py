"""CVM fetcher — downloads ZIP/CSV files from dados.cvm.gov.br with retry,
DNS rotation, and on-disk caching, then extracts and parses the CSV payload
into a list of dict rows.

Public surface:
    CVMFetcher().fetch(entity, doc_type, year=None, month=None) -> List[dict]

Used by src/pipeline/cvm_pipeline.py.
"""

import asyncio
import hashlib
import io
import itertools
import json
import logging
import os
import re
import socket
import time
import zipfile

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple

import aiofiles
import aiohttp
import dns.resolver
from aiohttp.abc import AbstractResolver

from src.parsers.streaming import RAGGED_ROW as RAGGED_ROW
from src.parsers.streaming import iter_csv_rows, iter_csv_stream, iter_zip_csv_rows, strict_decode

from . import conditional
from .cvm_config import config, dataset_config
from .http import Retry, SessionHolder, linear, retry_async

logger = logging.getLogger(__name__)


class RotatingDNSResolver(AbstractResolver):
    """DNS resolver that rotates explicit nameservers for host resolution."""

    def __init__(self, nameservers: List[str], timeout: float = 3.0):
        self.nameservers = nameservers
        self.timeout = timeout

    async def resolve(self, host: str, port: int = 0, family: int = socket.AF_UNSPEC) -> List[Dict[str, Any]]:
        def _resolve_sync() -> List[Dict[str, Any]]:
            for nameserver in self.nameservers:
                try:
                    resolver = dns.resolver.Resolver(configure=False)
                    resolver.nameservers = [nameserver]
                    resolver.lifetime = self.timeout
                    answers = resolver.resolve(host, "A")
                    results = [
                        {
                            "hostname": host,
                            "host": answer.to_text(),
                            "port": port,
                            "family": socket.AF_INET,
                            "proto": 0,
                            "flags": socket.AI_NUMERICHOST,
                        }
                        for answer in answers
                    ]
                    if results:
                        return results
                except Exception:
                    continue

            fallback = socket.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
            return [
                {
                    "hostname": host,
                    "host": addr[4][0],
                    "port": addr[4][1],
                    "family": addr[0],
                    "proto": addr[2],
                    "flags": addr[3],
                }
                for addr in fallback
            ]

        return await asyncio.to_thread(_resolve_sync)

    async def close(self) -> None:
        return None


class CVMHostUnreachable(RuntimeError):
    """dados.cvm.gov.br refused connections repeatedly — the host or our IP is blocked.

    Distinct from a transient timeout/5xx: a connect-level refusal is not fixed by
    retrying. In the 2026-06-10 backfill CVM refused every connection from the
    runner's IP, and the pipeline retried each of ~36 files three times with
    backoff — 4h22m of work that could never succeed, ending in a green CI run
    with two empty year partitions.
    """


_CDA_BLOCK_RE = re.compile(r"^(?P<fam>.*_BLC_)(?P<blk>\d+)_(?P<per>\d{4}|\d{6})\.csv$", re.I)


def _cda_block_key(name: str) -> Optional[Tuple[str, str, str]]:
    """(family, block, period) for a CDA block member, else None.

    'cda_fi_BLC_6_202608.csv' -> ('cda_fi_blc_', '6', '202608'). The period is
    4 digits (yearly HIST archive) or 6 (monthly). A member without this exact
    shape is not a CDA block and gets no sibling reasoning at all.
    """
    m = _CDA_BLOCK_RE.match(name.rsplit("/", 1)[-1])
    if not m:
        return None
    return m.group("fam").lower(), m.group("blk"), m.group("per")


def _cda_sibling_blocks(members: List[str], expected: str) -> List[str]:
    """Members that are OTHER blocks of the same CDA family and period.

    Their presence is what proves an archive is the right one when the
    requested block is missing: cda_fi_202608.zip holding BLC_1, BLC_2 and
    BLC_4 but no BLC_6 is CVM's partial current-month publication, not a
    wrong file. An empty result means no such proof exists.
    """
    want = _cda_block_key(expected)
    if want is None:
        return []
    fam, blk, per = want
    out = []
    for m in members:
        key = _cda_block_key(m)
        if key is not None and key[0] == fam and key[2] == per and key[1] != blk:
            out.append(m)
    return out


class CVMFetcher:
    """Fetch + parse CVM datasets. No storage, no HTTP API surface."""

    # Circuit breaker for host-level blocking, shared across instances/tasks: a
    # concurrent backfill runs many downloads, and once CVM starts refusing
    # connections outright every one of them is doomed. Counts CONSECUTIVE
    # connect-level failures and resets on any success, so a transient blip is
    # absorbed by the normal retry path while a real block trips it in seconds.
    _connect_failures: int = 0
    _CONNECT_FAILURE_LIMIT: int = int(os.getenv("CVM_CONNECT_FAILURE_LIMIT", "8"))

    # Latched once the breaker trips. Without it the breaker did not actually
    # abort anything: CVMHostUnreachable is a RuntimeError, and every ingest
    # method catches bare `except Exception`, writes the audit row and moves to
    # the next slice — so the raise only ended ONE slice. Measured on the 06:00
    # run of 2026-08-29: the limit is 8, and cvm_ingest_log recorded counts of
    # 39, 43, 51, 55, 56, 57 across twenty slices, each having paid its own
    # max_retries of connect attempts with backoff first. Roughly 40 minutes
    # spent proving the same block over and over.
    #
    # Latching keeps that structure (every slice still records its own honest
    # error row, non-CVM sources in the same run still land) while making the
    # remaining slices cost nothing: no socket, no backoff sleep.
    _host_unreachable: Optional["CVMHostUnreachable"] = None

    @classmethod
    def _raise_if_host_unreachable(cls) -> None:
        """Fail instantly once the host is known bad, instead of re-proving it."""
        if cls._host_unreachable is not None:
            raise cls._host_unreachable

    @classmethod
    def reset_circuit(cls) -> None:
        """Clear the breaker. For tests and long-lived processes."""
        cls._connect_failures = 0
        cls._host_unreachable = None

    @classmethod
    def _note_connect_failure(cls, url: str, exc: BaseException) -> None:
        cls._connect_failures += 1
        if cls._connect_failures >= cls._CONNECT_FAILURE_LIMIT:
            cls._host_unreachable = CVMHostUnreachable(
                f"{cls._connect_failures} consecutive connection failures to CVM "
                f"(last: {url} — {exc}). The host is down or this IP is blocked; "
                f"retrying cannot help. Aborting instead of grinding through every "
                f"remaining slice. Re-dispatch the run (a fresh runner usually gets "
                f"an unblocked IP), or raise CVM_CONNECT_FAILURE_LIMIT to override."
            )
            raise cls._host_unreachable

    @classmethod
    def _note_success(cls) -> None:
        cls._connect_failures = 0
        cls._host_unreachable = None

    def __init__(self) -> None:
        self.base_url = config.CVM_BASE_URL
        self.temp_dir = config.TEMP_DIR
        self.cache_dir = config.CACHE_DIR
        self.encoding = config.ENCODING
        self.separator = config.CSV_SEPARATOR
        self.timeout = config.REQUEST_TIMEOUT
        self.max_retries = config.MAX_RETRIES
        self.retry_delay = config.RETRY_DELAY
        self.dns_nameservers = [
            ns.strip()
            for ns in (config.CVM_DNS_NAMESERVERS or "").split(",")
            if ns.strip()
        ]
        os.makedirs(self.temp_dir, exist_ok=True)
        os.makedirs(self.cache_dir, exist_ok=True)
        # One lock per URL, so the several datasets that share a single ZIP
        # (the FIDC monthly ZIP alone backs mensal, tranche, tranche_flows and
        # aging) download it once instead of stampeding and overwriting each
        # other's cache file mid-read. See _download.
        self._url_locks: Dict[str, asyncio.Lock] = {}
        # Monotonic suffix source for atomic cache writes (see _save_cache).
        self._cache_seq = itertools.count()

    # ---------------------------------------------------------------- helpers
    def _normalize(self, value: str, label: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be a non-empty string")
        return value.strip().lower().replace("-", "_") if label == "doc_type" else value.strip().lower()

    def _resolve_doc_type_alias(self, entity: str, doc_type: str) -> str:
        available = dataset_config.get_available_doc_types(entity)
        if doc_type in available:
            return doc_type

        alias_map: Dict[str, tuple] = {
            "mensal": ("mensal", "inf_mensal"),
            "inf_mensal": ("inf_mensal", "mensal"),
            "trimestral": ("trimestral", "inf_trimestral"),
            "inf_trimestral": ("inf_trimestral", "trimestral"),
            "quadrimestral": ("quadrimestral", "inf_quadrimestral"),
            "inf_quadrimestral": ("inf_quadrimestral", "quadrimestral"),
            "anual": ("anual", "inf_anual"),
            "cra": ("cra_mensal",),
            "cri": ("cri_mensal",),
            "ots": ("ots_mensal",),
        }
        for candidate in alias_map.get(doc_type, ()):
            if candidate in available:
                return candidate
        if doc_type.startswith("inf_"):
            candidate = doc_type.removeprefix("inf_")
            if candidate in available:
                return candidate
        else:
            candidate = f"inf_{doc_type}"
            if candidate in available:
                return candidate
        raise ValueError(
            f"Unknown document type '{doc_type}' for entity '{entity}'. "
            f"Available: {', '.join(available)}"
        )

    # ---------------------------------------------------------------- DNS
    def _rotated_nameservers(self, attempt: int) -> List[str]:
        if not self.dns_nameservers:
            return []
        shift = attempt % len(self.dns_nameservers)
        return self.dns_nameservers[shift:] + self.dns_nameservers[:shift]

    def _rotation_key(self, attempt: int) -> int:
        """Which DNS order attempt ``attempt`` (0-based) uses; attempts with the same key share a session."""
        return attempt % len(self.dns_nameservers) if self.dns_nameservers else 0

    async def _build_session(self, timeout: aiohttp.ClientTimeout, attempt: int) -> aiohttp.ClientSession:
        rotated = self._rotated_nameservers(attempt)
        if not rotated:
            return aiohttp.ClientSession(timeout=timeout, trust_env=True)
        try:
            connector = aiohttp.TCPConnector(
                resolver=RotatingDNSResolver(nameservers=rotated),
                family=socket.AF_UNSPEC,
                ttl_dns_cache=300,
            )
            return aiohttp.ClientSession(timeout=timeout, connector=connector, trust_env=True)
        except Exception as exc:
            logger.warning(f"Custom DNS resolver unavailable, using system resolver: {exc}")
            return aiohttp.ClientSession(timeout=timeout, trust_env=True)

    # ---------------------------------------------------------------- cache
    def _cache_paths(self, url: str) -> Tuple[str, str]:
        key = hashlib.md5(url.encode()).hexdigest()
        return (
            os.path.join(self.cache_dir, f"{key}.cache"),
            os.path.join(self.cache_dir, f"{key}.meta"),
        )

    def _is_cache_valid(self, meta_path: str, max_age_hours: int = 24) -> bool:
        if not os.path.exists(meta_path):
            return False
        try:
            with open(meta_path, "r") as f:
                metadata = json.load(f)
            cached = datetime.fromisoformat(metadata["timestamp"])
            if cached.tzinfo is None:
                cached = cached.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - cached).total_seconds() / 3600 < max_age_hours
        except Exception:
            return False

    async def _load_cache(self, cache_path: str, meta_path: str) -> Optional[bytes]:
        if not os.path.exists(cache_path) or not self._is_cache_valid(meta_path):
            return None
        try:
            async with aiofiles.open(cache_path, "rb") as f:
                return await f.read()
        except Exception:
            return None

    def _cached_validator(self, meta_path: str) -> Optional[conditional.Validator]:
        """The validator stored next to a cache entry, None when it has none."""
        try:
            with open(meta_path, "r") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            return None
        if not (meta.get("etag") or meta.get("last_modified")):
            return None
        return conditional.Validator(meta.get("etag"), meta.get("last_modified"), meta.get("content_length"))

    async def _save_cache(
        self, cache_path: str, meta_path: str, content: bytes, url: str,
        validator: Optional[conditional.Validator] = None,
    ) -> None:
        """Write the cache entry atomically.

        Writing straight to cache_path let a concurrent reader observe a
        half-flushed ZIP ("File is not a zip file") and let two writers of the
        same URL interleave. Both are silent data loss: the slice just fails
        and the month goes missing until someone reads the logs. Write to a
        unique temp file in the same directory, then os.replace — which is
        atomic on POSIX — so a reader sees either the old entry or the new one.
        The payload lands before the metadata that advertises it as valid.
        """
        # A per-instance counter, not a name derived from the payload: id() is
        # recycled after GC, so two concurrent writers could otherwise pick the
        # same temp path and one would rename it out from under the other.
        suffix = f".{os.getpid()}.{next(self._cache_seq)}.tmp"
        tmp_cache = cache_path + suffix
        tmp_meta = meta_path + suffix
        try:
            async with aiofiles.open(tmp_cache, "wb") as f:
                await f.write(content)
            os.replace(tmp_cache, cache_path)

            metadata = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "url": url,
                "size": len(content),
            }
            if validator is not None:
                metadata.update(
                    etag=validator.etag, last_modified=validator.last_modified,
                    content_length=validator.content_length,
                )
            async with aiofiles.open(tmp_meta, "w") as f:
                await f.write(json.dumps(metadata, indent=2))
            os.replace(tmp_meta, meta_path)
        except Exception as exc:
            logger.warning(f"Cache write failed: {exc!r}")
            for stale in (tmp_cache, tmp_meta):
                try:
                    os.unlink(stale)
                except OSError:
                    pass

    # ---------------------------------------------------------------- validate params
    def _validate_params(self, entity: str, doc_type: str, year: Optional[int], month: Optional[int]) -> None:
        ds = dataset_config.get_dataset_config(entity, doc_type)
        url_pattern = ds["url_pattern"]
        if "{year}" in url_pattern and year is None:
            raise ValueError(f"year is required for {entity}/{doc_type}")
        if "{month" in url_pattern and month is None:
            raise ValueError(f"month is required for {entity}/{doc_type}")
        if year is not None:
            now = datetime.now(timezone.utc)
            if year < 2000 or year > now.year:
                raise ValueError(f"year must be between 2000 and {now.year}")
        if month is not None:
            if month < 1 or month > 12:
                raise ValueError("month must be between 1 and 12")
            if year is not None:
                now = datetime.now(timezone.utc)
                if year == now.year and month > now.month:
                    raise ValueError(
                        f"month {month} is in the future for year {year}; latest available is {now.month}"
                    )

    def _build_url(self, entity: str, doc_type: str, year: Optional[int], month: Optional[int]) -> Tuple[str, Dict]:
        ds = dataset_config.get_dataset_config(entity, doc_type)
        kwargs: Dict[str, Any] = {"base_url": self.base_url}
        if year is not None:
            kwargs["year"] = year
        if month is not None:
            kwargs["month"] = month
        return ds["url_pattern"].format(**kwargs), ds

    # ---------------------------------------------------------------- HTTP
    async def fre_archive(self, year: int) -> bytes:
        """Get the same cached annual ZIP used for the governance members."""
        self._validate_params("cia_aberta", "fre_capital_social", year, None)
        url, _ = self._build_url("cia_aberta", "fre_capital_social", year, None)
        return await self._download(url)

    async def bank_archive(self, year: int, month: int) -> bytes:
        """Use the same URL lock/cache as the other blocks, retaining original bytes."""
        self._validate_params("fi", "cda_bancos", year, month)
        url, _ = self._build_url("fi", "cda_bancos", year, month)
        return await self._download(url)

    async def fii_quarterly_archive(self, year: int) -> bytes:
        """The original bytes of one yearly quarterly-report ZIP (#1525)."""
        self._validate_params("fii", "trimestral_inquilino", year, None)
        url, _ = self._build_url("fii", "trimestral_inquilino", year, None)
        return await self._download(url)

    async def buyback_archive(self) -> bytes:
        """The original bytes of the one daily buyback ZIP. It has no year (#1526).

        Always asks the server. A copy from the disk cache would count as a check
        of a source that nobody asked.
        """
        url, _ = self._build_url("cia_aberta", "recompra_programa", None, None)
        return await self._download_uncached(url, *self._cache_paths(url))

    async def daily_archive(self, year: int, month: int) -> tuple[bytes, str, datetime | None]:
        """Fetch a fresh FI edition. A cached predecessor must not undo a newer one."""
        self._validate_params("fi", "inf_diario", year, month)
        url, _ = self._build_url("fi", "inf_diario", year, month)
        sources = conditional.current.get() or conditional.SliceSources()
        token = conditional.current.set(sources)
        try:
            archive = await self._download(url, fresh=True)
        finally:
            conditional.current.reset(token)
        seen = sources.seen.get(url)
        modified = parsedate_to_datetime(seen.last_modified) if seen and seen.last_modified else None
        if modified is not None and modified.utcoffset() is None:
            raise ValueError("FI daily Last-Modified has no time zone")
        return archive, url, modified

    async def _download(self, url: str, *, fresh: bool = False) -> bytes:
        cache_path, meta_path = self._cache_paths(url)
        if fresh:
            return await self._download_uncached(url, cache_path, meta_path)
        cached = await self._load_cache(cache_path, meta_path)
        if cached is not None:
            self._note_seen(url, self._cached_validator(meta_path))
            return cached

        # Single-flight: hold the per-URL lock across the download so the other
        # datasets sharing this ZIP wait for the first fetch instead of racing
        # it, then re-check the cache — by now the winner has populated it.
        lock = self._url_locks.setdefault(url, asyncio.Lock())
        async with lock:
            cached = await self._load_cache(cache_path, meta_path)
            if cached is not None:
                self._note_seen(url, self._cached_validator(meta_path))
                return cached
            return await self._download_uncached(url, cache_path, meta_path)

    @staticmethod
    def _note_seen(url: str, validator: Optional[conditional.Validator]) -> None:
        """Tell the slice being audited which version of ``url`` it is about to ingest."""
        sources = conditional.current.get()
        if sources is not None and validator is not None:
            sources.seen[url] = validator

    async def _download_uncached(self, url: str, cache_path: str, meta_path: str) -> bytes:
        # Cheapest possible check, before any socket or backoff: if the breaker
        # has already latched, this download cannot succeed either.
        self._raise_if_host_unreachable()
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        # A conditional request only for a slice that loaded this very file
        # before (conditional.py): its stored validator, or nothing.
        sources = conditional.current.get()
        stored = sources.validator_for(url) if sources is not None else None
        headers = stored.request_headers() if stored is not None else {}

        async def build(rotation: int) -> aiohttp.ClientSession:
            return await self._build_session(timeout, rotation)

        # One session per DNS order, shared by every attempt that uses that
        # order and closed when the download ends. It used to be a new session
        # (new pool, new TLS handshake) for every attempt.
        async with SessionHolder(build) as sessions:

            async def attempt(n: int) -> bytes:
                # n is 1-based; the DNS order rotates from 0, as it always has.
                session = await sessions.get(self._rotation_key(n - 1))
                try:
                    async with session.get(url, headers=headers or None) as response:
                        # Any HTTP response proves the host answered, so it clears
                        # the connect-failure breaker even when the status is an
                        # error. A 404 for a not-yet-published month is routine on
                        # the daily window and must never look like a block.
                        self._note_success()
                        if response.status == 404:
                            raise ValueError(f"Data not found at {url}")
                        if response.status == 304 and stored is not None:
                            raise conditional.SourceUnchanged(url, stored)
                        if response.status != 200:
                            raise RuntimeError(f"HTTP {response.status} from {url}")
                        content = await response.read()
                        validator = conditional.Validator.from_headers(response.headers)
                        await self._save_cache(cache_path, meta_path, content, url, validator)
                        self._note_seen(url, validator)
                        self._note_success()
                        return content
                except aiohttp.ClientConnectorError as exc:
                    # Connect-level refusal: the TCP/TLS handshake never happened, so
                    # this is the host or our IP, not the file. Retry locally (could be
                    # a blip) but count it — the breaker aborts the run once it is
                    # clearly systemic rather than repeating this for every slice.
                    self._note_connect_failure(url, exc)
                    raise Retry(exc) from exc
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    # asyncio.TimeoutError is listed EXPLICITLY: it is not an
                    # aiohttp.ClientError. aiohttp enforces ClientTimeout(total=)
                    # with its own timer and raises a bare asyncio.TimeoutError
                    # (== builtins.TimeoutError on 3.11+), so before this clause
                    # named it, a total-timeout escaped the loop on attempt 0 and
                    # max_retries never applied. That is the whole story behind the
                    # 2026-08-27 balancete backfill: 32 monthly slices died with a
                    # message-less "TimeoutError" after a single try. (Connect and
                    # sock-read timeouts were always retried — aiohttp raises
                    # ServerTimeoutError for those, which IS a ClientError.)
                    raise Retry(exc) from exc

            def exhausted(last: Optional[BaseException], n: int) -> BaseException:
                if last is None:
                    return RuntimeError(f"Download failed for {url}")
                if isinstance(last, aiohttp.ClientConnectorError):
                    return RuntimeError(
                        f"Download failed after {n} attempts "
                        f"(cannot connect to host): {last}"
                    )
                # A bare TimeoutError stringifies to "", so name the type and
                # the budget or the audit row says nothing diagnosable.
                detail = f"{type(last).__name__}: {last}" if str(last) else (
                    f"{type(last).__name__} after {self.timeout}s"
                )
                return RuntimeError(f"Download failed after {n} attempts: {detail}")

            return await retry_async(
                attempt,
                attempts=self.max_retries,
                backoff=linear(self.retry_delay),
                exhausted=exhausted,
            )

    # ---------------------------------------------------------------- parse
    def _select_zip_member(self, files: List[str], expected: str) -> str:
        """Pick the archive member `expected` names, or raise.

        There is deliberately NO fallback to "the first CSV in the archive". That
        fallback silently mislabelled data for years: FII `trimestral` configured
        `inf_trimestral_fii_{year}.csv`, a member that has never existed in the
        archive, so every ingest fell through to the alphabetically-first member
        (inf_trimestral_fii_alienacao_imovel_{year}.csv) and wrote property-SALE
        records into rows labelled doc_type='trimestral'. FII `anual`, FI
        `hist_inf_diario` and FI `hist_cda` were broken the same way. A row must
        be what its provenance says it is, so a pattern that matches nothing is
        now fatal and names the members it could have chosen from.
        """
        csvs = [f for f in files if f.lower().endswith(".csv")]
        if not csvs:
            raise ValueError(f"No CSV file found in ZIP. Files: {sorted(files)}")

        matches = [f for f in csvs if expected.lower() in f.lower()]
        if not matches:
            # Two different things produce "member not found", and they must
            # be logged differently (2026-09-01, health run 33558708450):
            #
            #   * the archive is the WRONG one, or the member was renamed —
            #     a source-drift regression the audit log must call an error;
            #   * the archive is the RIGHT one and CVM has simply not published
            #     this block yet: cda_fi_202608.zip carried BLC_1/2/4 but no
            #     BLC_6 (a partial current-month archive), and the 2005 HIST
            #     archive predates block 6 entirely. Re-fetching daily until
            #     CVM adds the member is correct; logging it 'error' every day
            #     is a standing false alarm on the health gate.
            #
            # Only the CDA block family (…_BLC_<n>_<period>.csv) is told apart:
            # sibling blocks for the SAME period prove the archive is the one
            # we meant, so the absence is publication, not drift. Any other
            # dataset keeps the fatal wording. Either way nothing falls back.
            siblings = _cda_sibling_blocks(csvs, expected)
            if siblings:
                raise ValueError(
                    f"ZIP member {expected!r} not published in this archive — "
                    f"{len(siblings)} sibling block(s) for the same period are "
                    f"present ({sorted(siblings)}), so the archive is the right "
                    f"one and this block has not been released yet. Refusing to "
                    f"fall back to another member."
                )
            raise ValueError(
                f"ZIP member {expected!r} not found in archive — refusing to fall "
                f"back to another member, which would silently ingest the wrong "
                f"dataset. Archive contains {len(csvs)} CSV member(s): "
                f"{sorted(csvs)}. Fix csv_name_pattern in src/fetchers/cvm_config.py."
            )
        if len(matches) > 1:
            # Prefer an exact basename hit before giving up: a substring pattern
            # can legitimately be a prefix of a longer sibling member.
            exact = [f for f in matches if f.rsplit("/", 1)[-1].lower() == expected.lower()]
            if len(exact) == 1:
                return exact[0]
            raise ValueError(
                f"ZIP member pattern {expected!r} is ambiguous — it matches "
                f"{sorted(matches)}. Make csv_name_pattern in "
                f"src/fetchers/cvm_config.py name exactly one member."
            )
        return matches[0]

    def _extract_csv_from_zip(
        self,
        zip_content: bytes,
        csv_name_pattern: str,
        year: Optional[int],
        month: Optional[int],
    ) -> str:
        expected = csv_name_pattern.format(year=year or "", month=month or "")
        with zipfile.ZipFile(io.BytesIO(zip_content)) as zf:
            csv_file = self._select_zip_member(zf.namelist(), expected)
            return strict_decode(zf.read(csv_file), self.encoding)

    def _parse_csv(
        self, csv_content: str, *, quote_none: bool = False, flag_ragged: bool = False,
        literal_fallback: bool = False,
    ) -> List[Dict[str, Any]]:
        return list(
            iter_csv_rows(
                io.StringIO(csv_content), separator=self.separator, quote_none=quote_none,
                flag_ragged=flag_ragged, literal_fallback=literal_fallback,
            )
        )

    # ---------------------------------------------------------------- public API
    async def fetch(
        self,
        entity: str,
        doc_type: str,
        year: Optional[int] = None,
        month: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """Download, decompress (if needed), and parse one CVM CSV. Returns
        the full list of row dicts. Caller is responsible for storage."""
        entity = self._normalize(entity, "entity")
        doc_type = self._normalize(doc_type, "doc_type")
        doc_type = self._resolve_doc_type_alias(entity, doc_type)

        self._validate_params(entity, doc_type, year, month)
        url, ds = self._build_url(entity, doc_type, year, month)
        logger.info(f"CVM fetch: {entity}/{doc_type} year={year} month={month} -> {url}")

        started = time.time()
        content = await self._download(url)

        quote_none = ds.get("quote_none", False)
        # Opt-in per dataset: mark rows whose field count differs from the
        # header (RAGGED_ROW) under default quoting too, for the ingest to drop.
        flag_ragged = ds.get("flag_ragged", False)
        # Opt-in per dataset: one row per line, a line read literally when
        # default quoting gives the wrong field count (#1510).
        literal_fallback = ds.get("literal_fallback", False)
        if ds["is_zip"]:
            expected = ds["csv_name_pattern"].format(year=year or "", month=month or "")
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                csv_file = self._select_zip_member(zf.namelist(), expected)
            rows = list(
                iter_zip_csv_rows(
                    content,
                    csv_file,
                    encoding=self.encoding,
                    separator=self.separator,
                    quote_none=quote_none,
                    flag_ragged=flag_ragged,
                    literal_fallback=literal_fallback,
                )
            )
        else:
            rows = list(
                iter_csv_stream(
                    io.BytesIO(content),
                    encoding=self.encoding,
                    separator=self.separator,
                    quote_none=quote_none,
                    flag_ragged=flag_ragged,
                    literal_fallback=literal_fallback,
                )
            )
        logger.info(f"CVM parse: {entity}/{doc_type} -> {len(rows)} rows in {time.time() - started:.1f}s")
        return rows

    # Backwards-compat alias used by pipeline imports written before the rename.
    download_and_parse = fetch
