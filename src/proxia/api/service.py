"""Live proxy selection and health caching."""

import asyncio
import time
from collections.abc import Callable

from cachetools import TTLCache

from proxia.api.validator import ProxyValidator
from proxia.models import AnonymityLevel, Profile, ProxyAddress, ProxyProtocol, ValidatedProxy
from proxia.pool import ProxyPool, matches_profile, normalize_domain

CHECK_CACHE_TTL_S = 30.0
CHECK_CACHE_MAXSIZE = 4096
CHECK_MAX_ATTEMPTS = 5
SESSION_CACHE_TTL_S = 600.0
SESSION_CACHE_MAXSIZE = 4096


class ProxyService:
    def __init__(
        self,
        *,
        pool: ProxyPool,
        countries: tuple[str, ...],
        validator: ProxyValidator,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pool = pool
        self.countries = tuple(country.strip().upper() for country in countries)
        self.validator = validator
        self.health: TTLCache[tuple[str, str], bool] = TTLCache(
            maxsize=CHECK_CACHE_MAXSIZE,
            ttl=CHECK_CACHE_TTL_S,
            timer=clock,
        )
        self.sessions: TTLCache[
            tuple[str, str, Profile, ProxyProtocol | None, AnonymityLevel | None, str],
            ProxyAddress,
        ] = TTLCache(
            maxsize=SESSION_CACHE_MAXSIZE,
            ttl=SESSION_CACHE_TTL_S,
            timer=clock,
        )

    @property
    def live(self) -> int:
        return self.pool.live

    async def is_healthy(self, entry: ValidatedProxy) -> bool:
        cache_key = (entry.proxy.key, entry.exit_ip)
        cached = self.health.get(cache_key)
        if cached is not None:
            return cached
        healthy = await self.validator(entry)
        self.pool.record_health(entry.proxy, healthy=healthy)
        self.health[cache_key] = healthy
        return healthy

    def _is_entry_eligible(
        self,
        entry: ValidatedProxy,
        *,
        country: str,
        profile: Profile,
        protocol: ProxyProtocol | None,
        anonymity: AnonymityLevel | None,
        exclude: set[str],
        domain: str,
    ) -> bool:
        if entry.geo.country_code != country:
            return False
        if not matches_profile(entry, profile):
            return False
        if protocol is not None and entry.proxy.protocol is not protocol:
            return False
        if anonymity is not None and entry.anonymity is not anonymity:
            return False
        if entry.proxy.host_port in exclude:
            return False
        if self.pool.is_in_cooldown(entry.proxy):
            return False
        return not (domain and self.pool.is_domain_quarantined(entry.proxy, domain))

    async def select(
        self,
        *,
        country: str,
        profile: Profile,
        exclude: set[str],
        protocol: ProxyProtocol | None = None,
        anonymity: AnonymityLevel | None = None,
        session: str | None = None,
        domain: str | None = None,
    ) -> ValidatedProxy | None:
        normalized_domain = normalize_domain(domain) if domain else ""
        session_key = (session, country, profile, protocol, anonymity, normalized_domain) if session else None
        if session_key is not None:
            pinned = self.sessions.get(session_key)
            if pinned is not None:
                entry = self.pool.entries.get(pinned)
                if (
                    entry is not None
                    and self._is_entry_eligible(
                        entry,
                        country=country,
                        profile=profile,
                        protocol=protocol,
                        anonymity=anonymity,
                        exclude=exclude,
                        domain=normalized_domain,
                    )
                    and await self.is_healthy(entry)
                ):
                    return entry
                self.sessions.pop(session_key, None)

        candidates = self.pool.candidates(
            country=country,
            profile=profile,
            protocol=protocol,
            anonymity=anonymity,
            exclude=exclude,
            limit=CHECK_MAX_ATTEMPTS,
            domain=normalized_domain or None,
        )
        if not candidates:
            return None
        first, *rest = candidates
        if await self.is_healthy(first):
            if session_key is not None:
                self.sessions[session_key] = first.proxy
            return first
        if rest:
            results = await asyncio.gather(*(self.is_healthy(entry) for entry in rest))
            for entry, ok in zip(rest, results, strict=True):
                if ok:
                    if session_key is not None:
                        self.sessions[session_key] = entry.proxy
                    return entry
        return None

    def provider_entries(
        self,
        *,
        country: str,
        profile: Profile,
        protocol: ProxyProtocol | None = None,
        anonymity: AnonymityLevel | None = None,
    ) -> list[ValidatedProxy]:
        entries = self.pool.candidates(
            country=country,
            profile=profile,
            protocol=protocol,
            anonymity=anonymity,
            limit=self.pool.max_upstreams_per_profile * 2,
        )
        # Prefer proxies without a fresh failure; fall back to all if none remain.
        stable = [entry for entry in entries if not self.pool.has_recent_failure(entry.proxy)]
        return (stable or entries)[: self.pool.max_upstreams_per_profile]
