from __future__ import annotations

import asyncio
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

import orjson
import zapros
from adaptix import ExtraSkip, P, Retort, name_mapping, validator
from adaptix.load_error import LoadError

from proxia.models import ProxyProtocol
from proxia.sources.feeds import (
    PROTOCOL_ALIASES,
    SourceFetchResult,
    fetch_source_outcome,
    is_global_ipv4,
)

PROXY5_JSON_URL = "https://proxy5.net/assets/data/free-proxies.json"


@dataclass(slots=True)
class Proxy5Item:
    ip_address: str
    port: int
    country_code: str = ""
    protocols: tuple[str, ...] = ()
    is_working: bool = True


PROXY5_RETORT = Retort(
    recipe=[
        name_mapping(Proxy5Item, extra_in=ExtraSkip()),
        validator(P[Proxy5Item].port, lambda port: 1 <= port <= 65535, "port out of range"),
        validator(P[Proxy5Item].ip_address, is_global_ipv4, "non-global IPv4"),
    ]
)


def extract_proxy5_proxies(body: str, *, countries: tuple[str, ...]) -> list[tuple[ProxyProtocol, str]]:
    try:
        payload = orjson.loads(body)
    except orjson.JSONDecodeError:
        return []
    if not isinstance(payload, dict) or not isinstance(raw_results := payload.get("results"), list):
        return []

    allowed = {country.strip().upper() for country in countries if country.strip()}
    results: list[tuple[ProxyProtocol, str]] = []
    for raw_item in raw_results:
        if not isinstance(raw_item, dict) or not raw_item.get("is_working", True):
            continue
        if allowed and str(raw_item.get("country_code", "")).strip().upper() not in allowed:
            continue
        try:
            item = PROXY5_RETORT.load(raw_item, Proxy5Item)
        except LoadError:
            continue
        hp = f"{item.ip_address}:{item.port}"
        protos = dict.fromkeys(
            proto
            for raw_proto in item.protocols
            if (proto := PROTOCOL_ALIASES.get(raw_proto.strip().lower())) is not None
        )
        results.extend((proto, hp) for proto in protos)
    return results


class Proxy5Feed:
    """Proxy5.net JSON feed filtered by target countries."""

    name = "proxy5"

    def __init__(self, *, url: str = PROXY5_JSON_URL) -> None:
        self.url = url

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
        if self.url in cooled_down_urls:
            return []
        outcome = await fetch_source_outcome(client, semaphore, self.url)
        if not outcome.ok or not outcome.body:
            return [
                SourceFetchResult(
                    url=self.url,
                    expected_protocol=ProxyProtocol.HTTP,
                    ok=False,
                    candidates=(),
                    retry_after_s=outcome.retry_after_s,
                )
            ]
        candidates = tuple(extract_proxy5_proxies(outcome.body, countries=countries))
        return [
            SourceFetchResult(
                url=self.url,
                expected_protocol=ProxyProtocol.HTTP,
                ok=True,
                candidates=candidates,
            )
        ]
