from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import maxminddb
import structlog
import zapros
from structlog.typing import FilteringBoundLogger

logger: FilteringBoundLogger = structlog.get_logger()

OPENASN_MMDB_URL = "https://github.com/openasn/openasn/releases/latest/download/openasn.mmdb"
MERGED_IP_MMDB_URL = "https://github.com/NetworkCats/Merged-IP-Data/releases/latest/download/Merged-IP.mmdb"
MMDB_FETCH_TIMEOUT_S = 120.0

FetchMmdb = Callable[[Path, str], Awaitable[bool]]


def normalize_ip(raw_ip: str) -> str | None:
    text = raw_ip.strip()
    if not text:
        return None
    try:
        ip_obj = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return str(ip_obj.ipv4_mapped)
    return str(ip_obj)


def make_retry_client() -> zapros.AsyncClient:
    return zapros.AsyncClient(
        zapros.RedirectMiddleware(
            zapros.RetryMiddleware(
                zapros.AsyncStdNetworkHandler(),
                max_attempts=3,
                backoff_factor=0.5,
                backoff_jitter=0.5,
            ),
            max_redirects=10,
        ),
    )


async def fetch_mmdb_file(dest_path: Path, url: str) -> bool:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(".mmdb.tmp")
    async with make_retry_client() as client:
        response = await client.get(url, context={"timeouts": {"total": MMDB_FETCH_TIMEOUT_S}})
        payload = await response.aread()
        if response.status != 200:
            raise RuntimeError(f"GET {url} returned HTTP {response.status}")
    if not payload:
        raise RuntimeError(f"GET {url} returned empty MMDB payload")
    tmp_path.write_bytes(payload)
    try:
        with maxminddb.open_database(tmp_path) as reader:
            reader.get("1.1.1.1")
        tmp_path.replace(dest_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise
    return True


class MmdbStore:
    """Manages local OpenASN + Merged-IP MMDB downloads and reader handles."""

    def __init__(
        self,
        *,
        openasn_path: Path,
        merged_path: Path,
        ttl_s: float,
        fetch_mmdb: FetchMmdb = fetch_mmdb_file,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.openasn_path = openasn_path
        self.merged_path = merged_path
        self.ttl_s = ttl_s
        self.fetch_mmdb = fetch_mmdb
        self.clock = clock
        self.loaded_at = 0.0
        self._openasn_reader: maxminddb.Reader | None = None
        self._merged_reader: maxminddb.Reader | None = None

    def close(self) -> None:
        if self._openasn_reader is not None:
            self._openasn_reader.close()
            self._openasn_reader = None
        if self._merged_reader is not None:
            self._merged_reader.close()
            self._merged_reader = None

    async def _download_mmdb(self, path: Path, url: str, label: str) -> bool:
        try:
            await self.fetch_mmdb(path, url)
        except Exception as exc:
            logger.warning("Classification MMDB unavailable, using existing/fallback rules", db=label, error=str(exc))
            return False
        return True

    async def ensure_databases(self) -> None:
        now = self.clock()
        has_files = self.openasn_path.exists() and self.merged_path.exists()
        if has_files and self.loaded_at > 0 and now - self.loaded_at < self.ttl_s:
            return
        if has_files:
            with contextlib.suppress(OSError):
                files_mtime = min(self.openasn_path.stat().st_mtime, self.merged_path.stat().st_mtime)
                if 0 <= now - files_mtime < self.ttl_s:
                    self.loaded_at = files_mtime
                    return
        results = await asyncio.gather(
            self._download_mmdb(self.openasn_path, OPENASN_MMDB_URL, "openasn"),
            self._download_mmdb(self.merged_path, MERGED_IP_MMDB_URL, "merged-ip"),
        )
        if not any(results):
            return
        self.close()
        self.loaded_at = now

    def _open_reader(self, path: Path, label: str) -> maxminddb.Reader | None:
        if not path.exists():
            return None
        try:
            return maxminddb.open_database(path)
        except Exception as exc:
            logger.warning("Failed to open MMDB, continuing without it", db=label, error=str(exc))
            return None

    def _ensure_readers(self) -> tuple[maxminddb.Reader | None, maxminddb.Reader | None]:
        if self._openasn_reader is None:
            self._openasn_reader = self._open_reader(self.openasn_path, "openasn")
        if self._merged_reader is None:
            self._merged_reader = self._open_reader(self.merged_path, "merged-ip")
        return self._openasn_reader, self._merged_reader

    @staticmethod
    def _lookup_reader(reader: maxminddb.Reader | None, normalized_ip: str | None) -> Mapping[str, Any] | None:
        if reader is None or normalized_ip is None:
            return None
        raw = reader.get(normalized_ip)
        return raw if isinstance(raw, Mapping) else None

    def lookup(self, raw_ip: str) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
        openasn_reader, merged_reader = self._ensure_readers()
        normalized = normalize_ip(raw_ip)
        return (
            self._lookup_reader(openasn_reader, normalized),
            self._lookup_reader(merged_reader, normalized),
        )
