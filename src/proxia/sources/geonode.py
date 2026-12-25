from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from collections.abc import Set as AbstractSet

import zapros

from proxia.models import ProxyProtocol
from proxia.sources.extraction import extract_structured_json_proxies
from proxia.sources.fetching import SourceFetchResult, fetch_source_outcome

GEONODE_API_URL = "https://proxylist.geonode.com/api/proxy-list"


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
        cooled_down_urls: AbstractSet[str] = frozenset(),
    ) -> list[SourceFetchResult]:
        results: list[SourceFetchResult] = []
        for page in range(1, self.max_pages + 1):
            url = self._build_url(page=page, country=country, protocols=protocols)
            if url in cooled_down_urls:
                break
            outcome = await fetch_source_outcome(client, semaphore, url)
            if not outcome.ok or not outcome.body:
                results.append(
                    SourceFetchResult(
                        url=url,
                        expected_protocol=expected_protocol,
                        ok=False,
                        candidates=(),
                        retry_after_s=outcome.retry_after_s,
                    )
                )
                break
            candidates = tuple(extract_structured_json_proxies(outcome.body, default_protocol=expected_protocol))
            results.append(
                SourceFetchResult(url=url, expected_protocol=expected_protocol, ok=True, candidates=candidates)
            )
            try:
                raw_data = json.loads(outcome.body).get("data")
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
        cooled_down_urls: AbstractSet[str] = frozenset(),
    ) -> list[SourceFetchResult]:
        jobs = [
            *(
                self._fetch_series(
                    client,
                    semaphore,
                    expected_protocol=ProxyProtocol.HTTP,
                    country=country,
                    cooled_down_urls=cooled_down_urls,
                )
                for country in countries
            ),
            self._fetch_series(
                client,
                semaphore,
                expected_protocol=ProxyProtocol.HTTP,
                protocols="http,https",
                cooled_down_urls=cooled_down_urls,
            ),
            self._fetch_series(
                client,
                semaphore,
                expected_protocol=ProxyProtocol.SOCKS5,
                protocols="socks5",
                cooled_down_urls=cooled_down_urls,
            ),
        ]
        nested = await asyncio.gather(*jobs)
        return [item for group in nested for item in group]
