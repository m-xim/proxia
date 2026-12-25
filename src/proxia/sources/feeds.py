from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet

import zapros

from proxia.models import ProxyProtocol
from proxia.sources.extraction import extract_global_proxies
from proxia.sources.fetching import SourceFetchResult, fetch_source_outcome
from proxia.sources.selection import build_sources


class TextListFeed:
    """Plain-text/JSON URL feed."""

    name = "text-lists"

    def __init__(self, *, extra_http_urls: Iterable[str] = (), extra_socks5_urls: Iterable[str] = ()) -> None:
        self.extra_http_urls = tuple(extra_http_urls)
        self.extra_socks5_urls = tuple(extra_socks5_urls)

    async def fetch(
        self,
        client: zapros.AsyncClient,
        semaphore: asyncio.Semaphore,
        *,
        countries: tuple[str, ...],
        max_sources_per_cycle: int,
        cycle_index: int,
        scores: Mapping[str, float],
        cooled_down_urls: AbstractSet[str] = frozenset(),
    ) -> list[SourceFetchResult]:
        selected = build_sources(
            countries,
            extra_http_urls=self.extra_http_urls,
            extra_socks5_urls=self.extra_socks5_urls,
            max_sources_per_cycle=max_sources_per_cycle,
            cycle_index=cycle_index,
            scores=scores,
            cooled_down_urls=cooled_down_urls,
        )
        jobs: list[tuple[ProxyProtocol, str]] = [
            *((ProxyProtocol.HTTP, url) for url in selected["http"]),
            *((ProxyProtocol.SOCKS5, url) for url in selected["socks5"]),
        ]
        unique_urls = list(dict.fromkeys(url for _, url in jobs))
        fetched = await asyncio.gather(*(fetch_source_outcome(client, semaphore, url) for url in unique_urls))
        by_url = {item.url: item for item in fetched}
        return [
            SourceFetchResult(
                url=url,
                expected_protocol=proto,
                ok=outcome.ok,
                candidates=tuple(extract_global_proxies(outcome.body, default_protocol=proto))
                if outcome.ok and outcome.body
                else (),
                retry_after_s=outcome.retry_after_s,
            )
            for proto, url in jobs
            for outcome in (by_url[url],)
        ]
