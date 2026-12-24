from collections.abc import Iterable
from pathlib import Path
from time import perf_counter

import structlog
import zapros
from structlog.typing import FilteringBoundLogger

from proxia.models import DEFAULT_COUNTRIES, ValidatedProxy
from proxia.settings import PrecheckedSettings
from proxia.sources.base import AdapterError, make_cached_http_client
from proxia.sources.parsing import normalize_countries, parse_proxy_payload

logger: FilteringBoundLogger = structlog.get_logger()


class PrecheckedListAdapter:
    """Prechecked monosans/proxy-list cold-start fallback."""

    name = "monosans-proxy-list"

    def __init__(
        self,
        settings: PrecheckedSettings,
        *,
        countries: Iterable[str] = DEFAULT_COUNTRIES,
        cache_path: Path | None = None,
        client: zapros.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.countries = tuple(sorted(normalize_countries(countries)))
        self._cache_path = cache_path
        self._external_client = client
        self._owned_client: zapros.AsyncClient | None = None

    def _get_client(self) -> zapros.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        if self._owned_client is None:
            self._owned_client = make_cached_http_client(
                cache_path=self._cache_path,
                max_attempts=3,
                backoff_factor=0.5,
            )
        return self._owned_client

    async def aclose(self) -> None:
        if self._owned_client is not None:
            await self._owned_client.aclose()
            self._owned_client = None

    async def fetch_payload(self) -> object:
        try:
            client = self._get_client()
            response = await client.get(
                self.settings.url,
                context={"timeouts": {"total": self.settings.timeout_s}},
            )
            status_code = response.status
            await response.aread()
            if status_code != 200:
                raise AdapterError(f"prechecked list returned HTTP {status_code}")
            try:
                return response.json
            except ValueError as exc:
                raise AdapterError(f"cannot parse prechecked list: {exc}") from exc
        except (zapros.ZaprosError, OSError) as exc:
            raise AdapterError(f"cannot fetch prechecked list: {exc}") from exc

    async def collect(self) -> list[ValidatedProxy]:
        started = perf_counter()
        payload = await self.fetch_payload()
        raw_count = len(payload) if isinstance(payload, list) else 0
        validated = parse_proxy_payload(payload, countries=self.countries, source=self.name)
        logger.info(
            "Prechecked proxy list parsed",
            adapter=self.name,
            duration_s=round(perf_counter() - started, 1),
            output_raw=raw_count,
            matched=len(validated),
        )
        return validated
