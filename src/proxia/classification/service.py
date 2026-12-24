from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

from proxia.classification.mmdb import FetchMmdb, MmdbStore, fetch_mmdb_file
from proxia.classification.rules import ClassificationRules
from proxia.models import ValidatedProxy


class ProxyClassifier(Protocol):
    async def ensure_databases(self) -> None: ...

    async def enrich(self, records: Sequence[ValidatedProxy]) -> list[ValidatedProxy]: ...

    def close(self) -> None: ...


class ClassificationEnricher:
    """Enriches validated proxies using MMDB lookups and classification rules."""

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        ttl_s: float,
        enabled: bool = True,
        openasn_path: Path | None = None,
        merged_path: Path | None = None,
        fetch_mmdb: FetchMmdb = fetch_mmdb_file,
        clock: Callable[[], float] = time.time,
    ) -> None:
        base_dir = cache_dir if cache_dir is not None else Path()
        self.enabled = enabled
        self.rules = ClassificationRules()
        self.mmdb = MmdbStore(
            openasn_path=openasn_path if openasn_path is not None else base_dir / "openasn.mmdb",
            merged_path=merged_path if merged_path is not None else base_dir / "Merged-IP.mmdb",
            ttl_s=ttl_s,
            fetch_mmdb=fetch_mmdb,
            clock=clock,
        )

    def close(self) -> None:
        self.mmdb.close()

    async def ensure_databases(self) -> None:
        if self.enabled:
            await self.mmdb.ensure_databases()

    async def enrich(self, records: Iterable[ValidatedProxy]) -> list[ValidatedProxy]:
        items = list(records)
        if not items or not self.enabled:
            return items
        await self.ensure_databases()
        lookup_cache: dict[str, tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]] = {}
        enriched: list[ValidatedProxy] = []
        for item in items:
            target_ip = item.exit_ip or item.proxy.host
            cached = lookup_cache.get(target_ip)
            if cached is None:
                cached = self.mmdb.lookup(target_ip)
                lookup_cache[target_ip] = cached
            openasn_rec, merged_rec = cached
            enriched.append(
                replace(
                    item,
                    geo=self.rules.apply(
                        item.geo,
                        openasn_record=openasn_rec,
                        merged_record=merged_rec,
                    ),
                )
            )
        return enriched
