from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

import stamina
import structlog
import zapros
from adaptix import ExtraSkip, Retort, name_mapping
from adaptix.load_error import LoadError
from cachetools import TTLCache
from structlog.typing import FilteringBoundLogger

from proxia.models import Profile, ValidatedProxy
from proxia.pool import ProxyPool, matches_profile, normalize_domain

logger: FilteringBoundLogger = structlog.get_logger()

PROVIDER_PREFIX_RE = re.compile(r"^(proxia-[A-Z]{2}-(?:best|residential|mobile|consumer|datacenter))-")


@dataclass(frozen=True, slots=True)
class MihomoConnection:
    id: str
    host: str
    chains: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MihomoProxyState:
    name: str
    alive: bool


@dataclass(frozen=True, slots=True)
class _RawConnMetadata:
    host: str = ""
    destinationIP: str = ""


@dataclass(frozen=True, slots=True)
class _RawConnection:
    id: str = ""
    metadata: _RawConnMetadata = field(default_factory=_RawConnMetadata)
    chains: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _ConnectionsPayload:
    connections: tuple[_RawConnection, ...] = ()


@dataclass(frozen=True, slots=True)
class _RawProxyInfo:
    alive: bool = True


@dataclass(frozen=True, slots=True)
class _ProxiesPayload:
    proxies: dict[str, _RawProxyInfo] = field(default_factory=dict)


MIHOMO_RETORT = Retort(
    recipe=[
        name_mapping(_RawConnMetadata, extra_in=ExtraSkip()),
        name_mapping(_RawConnection, extra_in=ExtraSkip()),
        name_mapping(_ConnectionsPayload, extra_in=ExtraSkip()),
        name_mapping(_RawProxyInfo, extra_in=ExtraSkip()),
        name_mapping(_ProxiesPayload, extra_in=ExtraSkip()),
    ]
)


class MihomoController(Protocol):
    async def get_connections(self) -> list[MihomoConnection]: ...
    async def close_connection(self, connection_id: str) -> bool: ...
    async def get_proxies(self) -> dict[str, MihomoProxyState]: ...
    async def update_provider(self, provider_name: str) -> bool: ...


class MihomoControllerClient:
    def __init__(
        self,
        *,
        base_url: str,
        secret: str = "",
        timeout_s: float = 3.0,
        client: zapros.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.timeout_s = max(0.2, timeout_s)
        self._client = client

    def _headers(self) -> dict[str, str]:
        if not self.secret:
            return {}
        return {"Authorization": f"Bearer {self.secret}"}

    async def _request_json(self, method: str, path: str) -> tuple[int, Any]:
        context: Any = {"timeouts": {"total": self.timeout_s}}
        if self._client is not None:
            response = await self._client.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers(),
                context=context,
            )
            body = await response.aread()
            return response.status, response.json if response.status == 200 and body else None
        async with zapros.AsyncClient(base_url=self.base_url, default_headers=self._headers()) as client:
            response = await client.request(method, path, context=context)
            body = await response.aread()
            return response.status, response.json if response.status == 200 and body else None

    async def get_connections(self) -> list[MihomoConnection]:
        try:
            status_code, raw_payload = await self._request_json("GET", "/connections")
            if status_code != 200 or raw_payload is None:
                return []
            parsed = MIHOMO_RETORT.load(raw_payload, _ConnectionsPayload)
        except OSError, TimeoutError, ValueError, LoadError, zapros.ZaprosError:
            return []
        connections: list[MihomoConnection] = []
        for item in parsed.connections:
            if not item.id:
                continue
            host = normalize_domain(item.metadata.host or item.metadata.destinationIP)
            chains = tuple(c for c in item.chains if c)
            connections.append(MihomoConnection(id=item.id, host=host, chains=chains))
        return connections

    async def close_connection(self, connection_id: str) -> bool:
        try:
            status_code, _ = await self._request_json("DELETE", f"/connections/{quote(connection_id, safe='')}")
        except OSError, TimeoutError, ValueError, zapros.ZaprosError:
            return False
        return status_code in (200, 204)

    async def get_proxies(self) -> dict[str, MihomoProxyState]:
        try:
            status_code, raw_payload = await self._request_json("GET", "/proxies")
            if status_code != 200 or raw_payload is None:
                return {}
            parsed = MIHOMO_RETORT.load(raw_payload, _ProxiesPayload)
        except OSError, TimeoutError, ValueError, LoadError, zapros.ZaprosError:
            return {}
        return {name: MihomoProxyState(name=name, alive=info.alive) for name, info in parsed.proxies.items()}

    async def update_provider(self, provider_name: str) -> bool:
        try:
            status_code, _ = await self._request_json("PUT", f"/providers/proxies/{quote(provider_name, safe='')}")
        except OSError, TimeoutError, ValueError, zapros.ZaprosError:
            return False
        return status_code in (200, 204)


def providers_for_entries(entries: Iterable[ValidatedProxy], *, chain_names: Iterable[str] = ()) -> list[str]:
    """Return affected mihomo provider names."""
    providers: set[str] = set()
    for name in chain_names:
        if match := PROVIDER_PREFIX_RE.match(name):
            providers.add(match.group(1))
    for entry in entries:
        country = entry.geo.country_code
        for profile in Profile:
            if matches_profile(entry, profile):
                providers.add(f"proxia-{country}-{profile.value}")
    return sorted(providers)


async def poll_mihomo_proxies_once(
    pool: ProxyPool,
    controller: MihomoController,
    *,
    health_cache: TTLCache[tuple[str, str], bool] | None = None,
) -> int:
    """Mark dead proxia upstreams from GET /proxies."""
    states = await controller.get_proxies()
    dead_count = 0
    for name, state in states.items():
        if not name.startswith("proxia-") or state.alive:
            continue
        for entry in pool.find_proxy(name):
            pool.record_health(entry.proxy, healthy=False)
            if health_cache is not None:
                health_cache[(entry.proxy.key, entry.exit_ip)] = False
            dead_count += 1
    return dead_count


async def run_mihomo_poller(
    pool: ProxyPool,
    controller: MihomoController,
    *,
    interval_s: float = 15.0,
    health_cache: TTLCache[tuple[str, str], bool] | None = None,
) -> None:
    """Background poller for dead upstreams."""
    while True:
        try:
            async for attempt in stamina.retry_context(
                on=Exception,
                attempts=3,
                wait_initial=0.5,
                wait_max=5.0,
                timeout=None,
            ):
                with attempt:
                    dead_count = await poll_mihomo_proxies_once(pool, controller, health_cache=health_cache)
            if dead_count:
                logger.info("Mihomo poller marked dead upstreams", count=dead_count)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Mihomo proxy poll failed", error=str(exc))
        await asyncio.sleep(interval_s)
