from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

import zapros

from proxia.models import ProxyProtocol
from proxia.sources.catalog import GEONODE_API_URL
from proxia.sources.feeds import SourceFetchResult, extract_structured_json_proxies, fetch_source_text


class GeonodeFeed:
    name = "geonode"

    def __init__(self, *, base_url: str = GEONODE_API_URL, page_limit: int = 500, max_pages: int = 2) -> None:
        self.base_url = base_url
        self.page_limit = max(1, page_limit)
        self.max_pages = max(1, max_pages)

    def _build_url(self, *, page: int, country: str | None = None, protocols: str | None = None) -> str:
        url = zapros.URL(self.base_url)
        url.search_params.set("limit", str(self.page_limit))
        url.search_params.set("page", str(page))
        url.search_params.set("sort_by", "lastChecked")
        url.search_params.set("sort_type", "desc")
        if country:
            url.search_params.set("country", country.upper())
        if protocols:
            url.search_params.set("protocols", protocols)
        return str(url)

    async def _fetch_series(
        self,
        client: zapros.AsyncClient,
        semaphore: asyncio.Semaphore,
        *,
        expected_protocol: ProxyProtocol,
        country: str | None = None,
        protocols: str | None = None,
    ) -> list[SourceFetchResult]:
        results: list[SourceFetchResult] = []
        for page in range(1, self.max_pages + 1):
            url = self._build_url(page=page, country=country, protocols=protocols)
            _, ok, body = await fetch_source_text(client, semaphore, url)
            if not ok or not body:
                results.append(SourceFetchResult(url=url, expected_protocol=expected_protocol, ok=False, candidates=()))
                break
            candidates = tuple(extract_structured_json_proxies(body, default_protocol=expected_protocol))
            results.append(
                SourceFetchResult(url=url, expected_protocol=expected_protocol, ok=True, candidates=candidates)
            )
            try:
                raw_data = json.loads(body).get("data")
            except ValueError:
                break
            if not isinstance(raw_data, list) or len(raw_data) < self.page_limit:
                break
        return results

    async def fetch(
        self,
        client: zapros.AsyncClient,
        semaphore: asyncio.Semaphore,
        *,
        countries: tuple[str, ...],
        max_sources_per_cycle: int,  # noqa: ARG002
        cycle_index: int,  # noqa: ARG002
        scores: Mapping[str, float],  # noqa: ARG002
    ) -> list[SourceFetchResult]:
        jobs = [
            *(
                self._fetch_series(client, semaphore, expected_protocol=ProxyProtocol.HTTP, country=country)
                for country in countries
            ),
            self._fetch_series(client, semaphore, expected_protocol=ProxyProtocol.HTTP, protocols="http,https"),
            self._fetch_series(client, semaphore, expected_protocol=ProxyProtocol.SOCKS5, protocols="socks5"),
        ]
        nested = await asyncio.gather(*jobs)
        return [item for group in nested for item in group]
