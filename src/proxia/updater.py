import asyncio
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter

import stamina
import structlog
from structlog.typing import FilteringBoundLogger

from proxia.api.validator import ProxyValidator
from proxia.classification.service import ClassificationEnricher, ProxyClassifier
from proxia.models import Profile, ValidatedProxy
from proxia.pool import PoolStats, ProxyPool
from proxia.settings import UpdaterSettings
from proxia.sources.base import CompositeAdapter, ProxyAdapter
from proxia.sources.prechecked import PrecheckedListAdapter
from proxia.sources.psc import ProxyScraperCheckerAdapter
from proxia.status import ApiStatus, StatusSnapshot, write_status
from proxia.storage.repository import ProxyStorage

PRECHECKED_SOURCE = PrecheckedListAdapter.name

logger: FilteringBoundLogger = structlog.get_logger()

REVALIDATE_CONCURRENCY = 32


@dataclass(frozen=True, slots=True)
class CycleResult:
    checked: int
    live: int
    profiles: dict[Profile, int]


class Updater:
    def __init__(
        self,
        settings: UpdaterSettings,
        *,
        pool: ProxyPool | None = None,
        adapter: ProxyAdapter | None = None,
        classifier: ProxyClassifier | None = None,
        storage: ProxyStorage | None = None,
        validator: ProxyValidator | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.pool = (
            pool if pool is not None else ProxyPool(max_upstreams_per_profile=settings.max_upstreams_per_profile)
        )
        self.storage: ProxyStorage | None = (
            storage
            if storage is not None
            else (ProxyStorage(settings.db_path) if settings.db_path is not None else None)
        )
        self._storage_ready = False
        if adapter is not None:
            self.adapter = adapter
        else:
            adapters: list[ProxyAdapter] = [
                ProxyScraperCheckerAdapter(
                    settings.checker,
                    countries=settings.countries,
                    storage=self.storage,
                    known_live_max_age_s=settings.known_live_max_age_s,
                )
            ]
            if settings.prechecked.enabled:
                adapters.append(
                    PrecheckedListAdapter(
                        settings.prechecked,
                        countries=settings.countries,
                        cache_path=settings.checker.work_dir / "http_cache_prechecked.db",
                    )
                )
            self.adapter = adapters[0] if len(adapters) == 1 else CompositeAdapter(adapters)
        self.classifier = (
            classifier
            if classifier is not None
            else ClassificationEnricher(
                cache_dir=settings.checker.work_dir,
                ttl_s=settings.classification.cache_ttl_s,
                enabled=settings.classification.enabled,
            )
        )
        self.validator = validator
        self.clock = clock
        self.wall_clock = wall_clock
        self.next_check = 0.0

    async def _ensure_storage(self) -> None:
        if self.storage is None or self._storage_ready:
            return
        await self.storage.initialize()
        self._storage_ready = True
        if self.pool.live == 0:
            snapshot = await self.storage.load_pool_state(
                now=self.wall_clock(),
                max_age_s=self.settings.pool_snapshot_max_age_s,
            )
            if snapshot.entries:
                self.pool.restore_snapshot(
                    snapshot.entries,
                    snapshot.stability,
                    snapshot.sources,
                    domain_stability=snapshot.domain_stability,
                    domain_quarantine=snapshot.domain_quarantine,
                )
                logger.info("Proxy pool restored from SQLite", live=self.pool.live)

    async def close(self) -> None:
        try:
            self.classifier.close()
        finally:
            try:
                await self.adapter.aclose()
            finally:
                if self.storage is not None and self._storage_ready:
                    if self.pool.live > 0:
                        try:
                            await self.storage.save_pool_state(self.pool, now=self.wall_clock())
                        except Exception as exc:
                            logger.warning("Failed to persist pool state to SQLite on close", error=str(exc))
                    await self.storage.close()
                    self._storage_ready = False

    async def refresh_pool(self, *, force: bool) -> int:
        await self._ensure_storage()
        now = self.clock()
        if not force and now < self.next_check:
            return 0
        try:
            await self.classifier.ensure_databases()
            collected = await self.adapter.collect()
            if self.validator is not None:
                collected = await self._verify_prechecked(collected)
            validated = await self.classifier.enrich(collected)
        except Exception as exc:
            retry_s = min(self.settings.retry_interval_s, self.settings.scrape_interval_s)
            self.next_check = self.clock() + retry_s
            logger.warning("Proxy check failed", error=str(exc), retry_s=retry_s)
            return 0
        self.pool.replace(validated)
        if self.storage is not None:
            try:
                await self.storage.sync_cycle(
                    validated,
                    now=self.wall_clock(),
                    proxy_ttl_s=self.settings.proxy_ttl_s,
                )
                await self.storage.save_pool_state(self.pool, now=self.wall_clock())
            except Exception as exc:
                logger.warning("Failed to sync proxy history to SQLite", error=str(exc))
        finished_at = self.clock()
        stats = self.pool.stats()
        if stats.live < self.settings.low_pool_threshold:
            retry_s = min(self.settings.retry_interval_s, self.settings.scrape_interval_s)
            self.next_check = finished_at + retry_s
            logger.warning(
                "Proxy pool is small, scheduling early retry",
                live=stats.live,
                threshold=self.settings.low_pool_threshold,
                retry_s=retry_s,
            )
        else:
            self.next_check = finished_at + self.settings.scrape_interval_s
        logger.info(
            "Proxy pool refreshed",
            checked=len(validated),
            live=stats.live,
            hosting=sum(1 for item in validated if item.geo.hosting),
            mobile=sum(1 for item in validated if item.geo.mobile),
            sources=dict(Counter(item.source for item in validated)),
            source_failure_rates=self.pool.source_failure_rates(),
        )
        return len(validated)

    async def _verify_entry(
        self,
        validator: ProxyValidator,
        entry: ValidatedProxy,
        semaphore: asyncio.Semaphore,
    ) -> tuple[ValidatedProxy, bool, float]:
        async with semaphore:
            started = perf_counter()
            ok = await validator(entry)
            latency_ms = round((perf_counter() - started) * 1000, 2)
            return entry, ok, latency_ms

    async def _verify_prechecked(self, collected: list[ValidatedProxy]) -> list[ValidatedProxy]:
        prechecked = [item for item in collected if item.source == PRECHECKED_SOURCE]
        validator = self.validator
        if not prechecked or validator is None:
            return collected
        others = [item for item in collected if item.source != PRECHECKED_SOURCE]
        semaphore = asyncio.Semaphore(REVALIDATE_CONCURRENCY)
        results = await asyncio.gather(*(self._verify_entry(validator, item, semaphore) for item in prechecked))
        verified_prechecked = [
            item
            if latency_ms <= 0
            else ValidatedProxy(
                proxy=item.proxy,
                source=item.source,
                exit_ip=item.exit_ip,
                latency_ms=latency_ms,
                geo=item.geo,
                anonymity=item.anonymity,
            )
            for item, ok, latency_ms in results
            if ok
        ]
        logger.info(
            "Verified prechecked proxies",
            total=len(prechecked),
            live=len(verified_prechecked),
        )
        return [*others, *verified_prechecked]

    async def revalidate_pool(self) -> tuple[int, int]:
        """Re-check active pool entries."""
        validator = self.validator
        if validator is None or self.pool.live == 0:
            return 0, 0
        entries = [entry for entry in self.pool.snapshot_entries() if not self.pool.is_in_cooldown(entry.proxy)]
        if not entries:
            return 0, 0
        semaphore = asyncio.Semaphore(REVALIDATE_CONCURRENCY)
        results = await asyncio.gather(*(self._verify_entry(validator, entry, semaphore) for entry in entries))
        alive = 0
        for entry, ok, latency_ms in results:
            self.pool.record_health(entry.proxy, healthy=ok)
            if ok:
                alive += 1
                self.pool.update_latency(entry.proxy, latency_ms)
        active_best = self.pool.stats().profiles.get(Profile.BEST, 0)
        if active_best < self.settings.low_pool_threshold:
            self.next_check = min(self.next_check, self.clock())
        if self.storage is not None:
            try:
                await self.storage.save_pool_state(self.pool, now=self.wall_clock())
            except Exception as exc:
                logger.warning("Failed to persist revalidated pool state", error=str(exc))
        logger.info("Revalidated active proxy pool", checked=len(entries), alive=alive, active_best=active_best)
        return len(entries), alive

    async def cycle(self, *, force_check: bool = False) -> CycleResult:
        checked = await self.refresh_pool(force=force_check)
        if checked == 0:
            await self.revalidate_pool()
        stats = self.pool.stats()
        self.write_status(checked=checked, stats=stats)
        logger.info(
            "Proxy pool cycle completed",
            checked=checked,
            live=stats.live,
            best=stats.profiles.get(Profile.BEST, 0),
            residential=stats.profiles.get(Profile.RESIDENTIAL, 0),
            mobile=stats.profiles.get(Profile.MOBILE, 0),
            consumer=stats.profiles.get(Profile.CONSUMER, 0),
        )
        return CycleResult(checked=checked, live=stats.live, profiles=stats.profiles)

    def write_status(self, *, checked: int, stats: PoolStats) -> None:
        snapshot = StatusSnapshot(
            updated_at=self.wall_clock(),
            countries=self.settings.countries,
            api=ApiStatus(host=self.settings.api.host, port=self.settings.api.port),
            checked=checked,
            live=stats.live,
            profiles=stats.profiles,
        )
        try:
            write_status(self.settings.status_path, snapshot)
        except OSError as exc:
            logger.warning("Failed to write proxia status", error=str(exc))

    async def run_forever(self) -> None:
        while True:
            try:
                async for attempt in stamina.retry_context(
                    on=Exception,
                    attempts=3,
                    wait_initial=1.0,
                    wait_max=10.0,
                    timeout=None,
                ):
                    with attempt:
                        await self.cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Proxy updater cycle failed", error=str(exc))
            await asyncio.sleep(self.settings.check_interval_s)
