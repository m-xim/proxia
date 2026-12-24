import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import hishel
import structlog
import zapros
from structlog.typing import FilteringBoundLogger

from proxia.models import ProxyAddress, ValidatedProxy

logger: FilteringBoundLogger = structlog.get_logger()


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
        zapros.CacheMiddleware(
            zapros.RetryMiddleware(
                zapros.AsyncStdNetworkHandler(),
                max_attempts=max_attempts,
                backoff_factor=backoff_factor,
                backoff_jitter=backoff_factor,
            ),
            storage=storage,
            rfc=True,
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
