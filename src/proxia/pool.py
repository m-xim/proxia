from __future__ import annotations

import heapq
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from cachetools import TLRUCache

from proxia.models import (
    MAX_UPSTREAMS_PER_PROFILE,
    AnonymityLevel,
    Profile,
    ProxyAddress,
    ProxyProtocol,
    ValidatedProxy,
    build_proxy_url,
)

STABILITY_HISTORY_CYCLES = 10
STABILITY_WINDOW_SIZE = 16
SMOOTHING_PRIOR = 4.0
COOLDOWN_FAILURE_THRESHOLD = 2
COOLDOWN_DURATION_S = 180.0
DOMAIN_QUARANTINE_DURATION_S = 600.0
DOMAIN_QUARANTINE_MAXSIZE = 16384

MIHOMO_NAME_RE = re.compile(
    r"^proxia-[A-Z]{2}-(?:best|residential|mobile|consumer|datacenter)-(?P<protocol>http|socks5)-(?P<host>.+)-(?P<port>\d+)(?:-\d+)?$"
)


def normalize_domain(raw: str) -> str:
    """Extract lowercase hostname from domain, host:port, or URL."""
    value = raw.strip().lower()
    if not value:
        return ""
    if "://" in value:
        host = urlsplit(value).hostname or ""
    else:
        host = urlsplit(f"//{value}").hostname or value.split("/")[0].split(":")[0]
    return host.strip().rstrip(".")


@dataclass(frozen=True, slots=True)
class PoolStats:
    live: int
    profiles: dict[Profile, int]


@dataclass(frozen=True, slots=True)
class StabilityRecord:
    """Sliding-window stats and cooldown state."""

    outcomes: tuple[bool, ...] = ()
    last_seen: int = 0
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    successes: int = 0
    failures: int = 0

    @property
    def failure_rate(self) -> float:
        if self.outcomes:
            attempts = len(self.outcomes)
            fails = sum(1 for ok in self.outcomes if not ok)
        else:
            attempts = self.successes + self.failures
            fails = self.failures
        if attempts == 0:
            return 0.0
        return fails / (attempts + SMOOTHING_PRIOR)


def matches_profile(entry: ValidatedProxy, profile: Profile) -> bool:
    if profile is Profile.RESIDENTIAL:
        return not entry.geo.hosting and not entry.geo.mobile and entry.anonymity is not AnonymityLevel.TRANSPARENT
    if profile is Profile.MOBILE:
        return entry.geo.mobile and entry.anonymity is not AnonymityLevel.TRANSPARENT
    if profile is Profile.CONSUMER:
        return not entry.geo.hosting and entry.anonymity is not AnonymityLevel.TRANSPARENT
    if profile is Profile.DATACENTER:
        return entry.geo.hosting
    return True


class ProxyPool:
    """Validated proxy pool ranked by stability and latency."""

    def __init__(
        self,
        *,
        max_upstreams_per_profile: int = MAX_UPSTREAMS_PER_PROFILE,
        clock: Callable[[], float] = time.time,
        cooldown_threshold: int = COOLDOWN_FAILURE_THRESHOLD,
        cooldown_duration_s: float = COOLDOWN_DURATION_S,
        domain_quarantine_duration_s: float = DOMAIN_QUARANTINE_DURATION_S,
    ) -> None:
        self.entries: dict[ProxyAddress, ValidatedProxy] = {}
        self._by_host_port: dict[str, list[ValidatedProxy]] = {}
        self.stability: dict[str, StabilityRecord] = {}
        self.sources: dict[str, StabilityRecord] = {}
        self.domain_stability: dict[tuple[str, str], StabilityRecord] = {}
        self.clock = clock
        self.domain_quarantine: TLRUCache[tuple[str, str], float] = TLRUCache(
            maxsize=DOMAIN_QUARANTINE_MAXSIZE,
            ttu=lambda _key, until, _now: until,
            timer=self.clock,
        )
        self.cycle = 0
        self.max_upstreams_per_profile = max(1, max_upstreams_per_profile)
        self.cooldown_threshold = max(1, cooldown_threshold)
        self.cooldown_duration_s = max(0.0, cooldown_duration_s)
        self.domain_quarantine_duration_s = max(0.0, domain_quarantine_duration_s)

    def _rebuild_index(self) -> None:
        index: dict[str, list[ValidatedProxy]] = {}
        for entry in self.entries.values():
            index.setdefault(entry.proxy.host_port, []).append(entry)
        self._by_host_port = index

    def _next_record(
        self,
        previous: StabilityRecord,
        *,
        healthy: bool,
        cycle: int,
        apply_cooldown: bool,
    ) -> StabilityRecord:
        outcomes = (*previous.outcomes, healthy)[-STABILITY_WINDOW_SIZE:]
        successes = sum(1 for ok in outcomes if ok)
        failures = len(outcomes) - successes
        if healthy:
            consecutive_failures = 0
            cooldown_until = 0.0
        else:
            consecutive_failures = previous.consecutive_failures + 1
            if apply_cooldown and consecutive_failures >= self.cooldown_threshold:
                cooldown_until = self.clock() + self.cooldown_duration_s
            else:
                cooldown_until = previous.cooldown_until
        return StabilityRecord(
            outcomes=outcomes,
            last_seen=cycle,
            consecutive_failures=consecutive_failures,
            cooldown_until=cooldown_until,
            successes=successes,
            failures=failures,
        )

    def record(
        self,
        records: dict[str, StabilityRecord],
        key: str,
        *,
        healthy: bool,
        cycle: int,
        apply_cooldown: bool = True,
    ) -> StabilityRecord:
        previous = records.get(key, StabilityRecord())
        updated = self._next_record(previous, healthy=healthy, cycle=cycle, apply_cooldown=apply_cooldown)
        records[key] = updated
        return updated

    def prune_stability(self) -> None:
        active = {str(proxy) for proxy in self.entries}
        self.stability = {
            key: record
            for key, record in self.stability.items()
            if key in active or self.cycle - record.last_seen <= STABILITY_HISTORY_CYCLES
        }
        active_sources = {entry.source for entry in self.entries.values()}
        self.sources = {
            source: record
            for source, record in self.sources.items()
            if source in active_sources or self.cycle - record.last_seen <= STABILITY_HISTORY_CYCLES
        }
        self.domain_stability = {
            (domain, key): record
            for (domain, key), record in self.domain_stability.items()
            if key in active or self.cycle - record.last_seen <= STABILITY_HISTORY_CYCLES
        }
        self.domain_quarantine.expire()
        for q_key in [k for k in self.domain_quarantine if k[1] not in active]:
            self.domain_quarantine.pop(q_key, None)

    def replace(self, validated: Iterable[ValidatedProxy]) -> None:
        new_entries = {item.proxy: item for item in validated}
        previous_entries = self.entries
        self.cycle += 1
        for proxy, old_entry in previous_entries.items():
            new_entry = new_entries.get(proxy)
            if new_entry is None:
                self.record(self.stability, str(proxy), healthy=False, cycle=self.cycle)
            if new_entry is None or new_entry.source != old_entry.source:
                self.record(self.sources, old_entry.source, healthy=False, cycle=self.cycle, apply_cooldown=False)
        for entry in new_entries.values():
            self.record(self.stability, str(entry.proxy), healthy=True, cycle=self.cycle)
            self.record(self.sources, entry.source, healthy=True, cycle=self.cycle, apply_cooldown=False)
        self.entries = new_entries
        self._rebuild_index()
        self.prune_stability()

    def restore_snapshot(
        self,
        entries: Iterable[ValidatedProxy],
        stability: dict[str, StabilityRecord] | None = None,
        sources: dict[str, StabilityRecord] | None = None,
        domain_stability: dict[tuple[str, str], StabilityRecord] | None = None,
        domain_quarantine: dict[tuple[str, str], float] | None = None,
    ) -> None:
        """Restore snapshot without penalizing missing entries."""
        self.entries = {item.proxy: item for item in entries}
        self._rebuild_index()
        self.stability = dict(stability or {})
        self.sources = dict(sources or {})
        self.domain_stability = dict(domain_stability or {})
        self.domain_quarantine.clear()
        if domain_quarantine:
            self.domain_quarantine.update(domain_quarantine)
        self.cycle = 0

    def record_health(self, proxy: ProxyAddress, *, healthy: bool) -> StabilityRecord:
        return self.record(self.stability, str(proxy), healthy=healthy, cycle=self.cycle)

    def _is_in_cooldown_at(self, proxy: ProxyAddress, now: float) -> bool:
        record = self.stability.get(str(proxy))
        if record is None or record.cooldown_until <= 0.0:
            return False
        return record.cooldown_until > now

    def has_recent_failure(self, proxy: ProxyAddress) -> bool:
        record = self.stability.get(str(proxy))
        return record is not None and record.consecutive_failures > 0

    def is_in_cooldown(self, proxy: ProxyAddress) -> bool:
        return self._is_in_cooldown_at(proxy, self.clock())

    def quarantine_domain(
        self,
        proxy: ProxyAddress,
        domain: str,
        *,
        duration_s: float | None = None,
    ) -> None:
        normalized = normalize_domain(domain)
        if not normalized:
            return
        ttl = self.domain_quarantine_duration_s if duration_s is None else max(0.0, duration_s)
        self.domain_quarantine[(normalized, str(proxy))] = self.clock() + ttl
        self.record_domain_outcome(proxy, normalized, healthy=False)

    def is_domain_quarantined(self, proxy: ProxyAddress, domain: str) -> bool:
        normalized = normalize_domain(domain)
        if not normalized:
            return False
        return (normalized, str(proxy)) in self.domain_quarantine

    def record_domain_outcome(self, proxy: ProxyAddress, domain: str, *, healthy: bool) -> None:
        normalized = normalize_domain(domain)
        if not normalized:
            return
        key = (normalized, str(proxy))
        previous = self.domain_stability.get(key, StabilityRecord())
        self.domain_stability[key] = self._next_record(
            previous,
            healthy=healthy,
            cycle=self.cycle,
            apply_cooldown=False,
        )
        if healthy:
            self.domain_quarantine.pop(key, None)

    def set_anonymity(self, proxy: ProxyAddress, anonymity: AnonymityLevel) -> None:
        entry = self.entries.get(proxy)
        if entry is not None and entry.anonymity is not anonymity:
            updated = replace(entry, anonymity=anonymity)
            self.entries[proxy] = updated
            bucket = self._by_host_port.get(proxy.host_port)
            if bucket is not None:
                self._by_host_port[proxy.host_port] = [updated if item.proxy == proxy else item for item in bucket]

    def update_latency(self, proxy: ProxyAddress, latency_ms: float) -> None:
        """Update latency via EMA."""
        entry = self.entries.get(proxy)
        if entry is None or latency_ms < 0:
            return
        smoothed = round(0.6 * entry.latency_ms + 0.4 * latency_ms, 2) if entry.latency_ms > 0 else round(latency_ms, 2)
        if smoothed != entry.latency_ms:
            updated = replace(entry, latency_ms=smoothed)
            self.entries[proxy] = updated
            bucket = self._by_host_port.get(proxy.host_port)
            if bucket is not None:
                self._by_host_port[proxy.host_port] = [updated if item.proxy == proxy else item for item in bucket]

    def find_proxy(self, identifier: str) -> list[ValidatedProxy]:
        """Find entries by URL, host:port, key, or mihomo name."""
        raw = identifier.strip()
        if not raw:
            return []
        if match := MIHOMO_NAME_RE.match(raw):
            protocol = ProxyProtocol(match.group("protocol"))
            host_port = f"{match.group('host')}:{match.group('port')}"
            return [entry for entry in self._by_host_port.get(host_port, ()) if entry.proxy.protocol is protocol]
        if raw in self._by_host_port:
            return list(self._by_host_port[raw])
        return [
            entry
            for entry in self.entries.values()
            if raw in (entry.proxy.key, build_proxy_url(entry.proxy), entry.proxy.host_port)
        ]

    @property
    def live(self) -> int:
        return len(self.entries)

    def _rank_key_normalized(
        self,
        entry: ValidatedProxy,
        *,
        normalized_domain: str = "",
    ) -> tuple[bool, bool, float, str]:
        domain_failure_rate = 0.0
        proxy_str = str(entry.proxy)
        if normalized_domain:
            domain_record = self.domain_stability.get((normalized_domain, proxy_str))
            if domain_record is not None:
                domain_failure_rate = domain_record.failure_rate
        record = self.stability.get(proxy_str)
        recently_failed = record is not None and record.consecutive_failures > 0
        failure_rate = record.failure_rate if record is not None else 0.0
        source_record = self.sources.get(entry.source)
        source_failure_rate = source_record.failure_rate if source_record is not None else 0.0
        effective_score = round(
            entry.latency_ms + domain_failure_rate * 5000.0 + failure_rate * 3000.0 + source_failure_rate * 1000.0,
            4,
        )
        return (
            recently_failed,
            entry.geo.hosting,
            effective_score,
            proxy_str,
        )

    def rank_key(
        self,
        entry: ValidatedProxy,
        *,
        domain: str | None = None,
    ) -> tuple[bool, bool, float, str]:
        normalized = normalize_domain(domain) if domain else ""
        return self._rank_key_normalized(entry, normalized_domain=normalized)

    def live_sorted(self, *, domain: str | None = None) -> list[ValidatedProxy]:
        normalized = normalize_domain(domain) if domain else ""
        return sorted(
            self.entries.values(),
            key=lambda entry: self._rank_key_normalized(entry, normalized_domain=normalized),
        )

    def candidates(
        self,
        *,
        country: str | None = None,
        profile: Profile = Profile.BEST,
        protocol: ProxyProtocol | None = None,
        anonymity: AnonymityLevel | None = None,
        exclude: set[str] | None = None,
        limit: int | None = None,
        domain: str | None = None,
    ) -> list[ValidatedProxy]:
        """Return top matching entries."""
        country_code = country.strip().upper() if country is not None else None
        normalized_domain = normalize_domain(domain) if domain else ""
        excluded = exclude or set()
        now = self.clock()
        filtered: list[ValidatedProxy] = []
        for entry in self.entries.values():
            if country_code is not None and entry.geo.country_code != country_code:
                continue
            if not matches_profile(entry, profile):
                continue
            if protocol is not None and entry.proxy.protocol is not protocol:
                continue
            if anonymity is not None and entry.anonymity is not anonymity:
                continue
            if entry.proxy.host_port in excluded:
                continue
            if self._is_in_cooldown_at(entry.proxy, now):
                continue
            if normalized_domain and (normalized_domain, str(entry.proxy)) in self.domain_quarantine:
                continue
            filtered.append(entry)

        if not filtered:
            return []
        if limit is not None and limit <= 0:
            return []
        if limit is not None and len(filtered) > limit:
            return heapq.nsmallest(
                limit,
                filtered,
                key=lambda entry: self._rank_key_normalized(entry, normalized_domain=normalized_domain),
            )
        return sorted(
            filtered,
            key=lambda entry: self._rank_key_normalized(entry, normalized_domain=normalized_domain),
        )

    def live_for_profile(self, profile: Profile) -> list[ValidatedProxy]:
        return self.candidates(profile=profile, limit=self.max_upstreams_per_profile)

    def live_for_country(self, country_code: str) -> list[ValidatedProxy]:
        return self.candidates(country=country_code, limit=self.max_upstreams_per_profile)

    def snapshot_entries(self) -> list[ValidatedProxy]:
        return list(self.entries.values())

    def stability_snapshot(self) -> dict[str, StabilityRecord]:
        return dict(self.stability)

    def source_stability_snapshot(self) -> dict[str, StabilityRecord]:
        return dict(self.sources)

    def source_failure_rates(self) -> dict[str, float]:
        return {source: round(record.failure_rate, 4) for source, record in sorted(self.sources.items())}

    def stats(self) -> PoolStats:
        now = self.clock()
        counts = dict.fromkeys(Profile, 0)
        cap = self.max_upstreams_per_profile
        for entry in self.entries.values():
            if self._is_in_cooldown_at(entry.proxy, now):
                continue
            for profile in Profile:
                if counts[profile] < cap and matches_profile(entry, profile):
                    counts[profile] += 1
        return PoolStats(live=self.live, profiles=counts)
