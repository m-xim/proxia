import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import hishel
import structlog
import zapros
from aiolimiter import AsyncLimiter
from fake_useragent import UserAgent
from structlog.typing import FilteringBoundLogger

from proxia.models import ProxyAddress, ValidatedProxy

logger: FilteringBoundLogger = structlog.get_logger()

USER_AGENT = UserAgent().chrome


class UserAgentMiddleware(zapros.AsyncBaseMiddleware):
    def __init__(self, next_handler: zapros.AsyncBaseHandler, *, user_agent: UserAgent | None = None) -> None:
        self.async_next = next_handler
        self.user_agent = user_agent or UserAgent()

    async def ahandle(self, request: zapros.Request) -> zapros.Response:
        current = request.headers.get("User-Agent", "")
        if not current or current.startswith("python-zapros"):
            request.headers["User-Agent"] = self.user_agent.chrome
        return await self.async_next.ahandle(request)


class HostRateLimitMiddleware(zapros.AsyncBaseMiddleware):
    def __init__(
        self,
        next_handler: zapros.AsyncBaseHandler,
        *,
        max_rate: float = 2.0,
        time_period: float = 1.0,
    ) -> None:
        self.async_next = next_handler
        self.max_rate = max_rate
        self.time_period = time_period
        self.limiters: dict[str, AsyncLimiter] = {}

    async def ahandle(self, request: zapros.Request) -> zapros.Response:
        host = (request.url.host or "").lower()
        if not host:
            return await self.async_next.ahandle(request)
        limiter = self.limiters.get(host)
        if limiter is None:
            limiter = AsyncLimiter(self.max_rate, self.time_period)
            self.limiters[host] = limiter
        async with limiter:
            return await self.async_next.ahandle(request)


def make_cached_http_client(
    *,
    cache_path: Path | None = None,
    max_attempts: int = 3,
    backoff_factor: float = 0.5,
) -> zapros.AsyncClient:
    if cache_path is not None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
    storage = hishel.AsyncSqliteStorage(database_path=str(cache_path) if cache_path is not None else ":memory:")
    return zapros.AsyncClient(
        UserAgentMiddleware(
            zapros.CacheMiddleware(
                zapros.RetryMiddleware(
                    HostRateLimitMiddleware(zapros.AsyncStdNetworkHandler()),
                    max_attempts=max_attempts,
                    backoff_factor=backoff_factor,
                    backoff_jitter=backoff_factor,
                ),
                storage=storage,
                rfc=True,
            ),
        ),
    )


class AdapterError(RuntimeError): ...


class ProxyAdapter(Protocol):
    name: str

    async def collect(self) -> list[ValidatedProxy]: ...

    async def aclose(self) -> None: ...


class CompositeAdapter:
    name = "composite"

    def __init__(self, adapters: Sequence[ProxyAdapter]) -> None:
        if not adapters:
            raise ValueError("CompositeAdapter requires at least one adapter")
        self.adapters = tuple(adapters)

    async def aclose(self) -> None:
        results = await asyncio.gather(*(adapter.aclose() for adapter in self.adapters), return_exceptions=True)
        errors: list[Exception] = []
        for result in results:
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                errors.append(result)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("failed to close proxy adapters", errors)

    async def collect(self) -> list[ValidatedProxy]:
        results = await asyncio.gather(*(adapter.collect() for adapter in self.adapters), return_exceptions=True)
        merged: dict[ProxyAddress, ValidatedProxy] = {}
        failures: list[str] = []
        for adapter, result in zip(self.adapters, results, strict=True):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                failures.append(f"{adapter.name}: {result}")
                logger.warning("Proxy adapter failed", adapter=adapter.name, error=str(result))
                continue
            logger.info("Proxy adapter collected", adapter=adapter.name, count=len(result))
            for item in result:
                merged.setdefault(item.proxy, item)
        if not merged and len(failures) == len(self.adapters):
            raise AdapterError("all proxy adapters failed: " + "; ".join(failures))
        return sorted(merged.values(), key=ValidatedProxy.rank_key)
