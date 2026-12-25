from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from itertools import cycle, islice

from proxia.models import ProxyProtocol
from proxia.sources.catalog import (
    ADVFP_COUNTRY_URL,
    FUSIONPROXIES_COUNTRY,
    HPROXY_HTTP,
    HPROXY_SOCKS5,
    HTTP_SOURCES,
    MAXIMILIANFEIX_COUNTRY,
    MIXED_SOURCES,
    MONOSANS_HTTP,
    MONOSANS_SOCKS5,
    PROXIFLY_COUNTRY,
    PROXMINT_COUNTRY_URL,
    PROXYCHECK_COUNTRY_URL,
    PROXYSCRAPE_URL,
    SOCKS5_SOURCES,
)
from proxia.sources.parsing import normalize_countries


def rotate_pick(items: Sequence[str], count: int, cycle_index: int) -> list[str]:
    if count <= 0 or not items:
        return []
    start = (cycle_index * count) % len(items)
    return list(islice(cycle(items), start, start + min(count, len(items))))


def select_sources(
    core: set[str],
    secondary: set[str],
    *,
    max_sources: int,
    cycle_index: int,
    scores: Mapping[str, float] | None = None,
) -> tuple[str, ...]:
    ordered_secondary = sorted(secondary - core)
    if max_sources <= 0 or len(core) + len(ordered_secondary) <= max_sources:
        return tuple(sorted(core | secondary))
    slots = max(0, max_sources - len(core))
    if slots == 0 or not ordered_secondary:
        return tuple(sorted(core))

    if not scores:
        return tuple(sorted(core | set(rotate_pick(ordered_secondary, slots, cycle_index))))

    ranked = sorted(ordered_secondary, key=lambda url: (-scores.get(url, 1.0), url))
    explore_slots = max(1, slots // 4) if slots > 1 and len(ranked) > slots else 0
    top_slots = min(slots - explore_slots, len(ranked))
    picked = set(ranked[:top_slots]) | set(rotate_pick(ranked[top_slots:], explore_slots, cycle_index))
    return tuple(sorted(core | picked))


def build_sources(
    countries: Iterable[str],
    *,
    extra_http_urls: Iterable[str] = (),
    extra_socks5_urls: Iterable[str] = (),
    max_sources_per_cycle: int = 0,
    cycle_index: int = 0,
    scores: Mapping[str, float] | None = None,
    cooled_down_urls: AbstractSet[str] = frozenset(),
) -> dict[str, tuple[str, ...]]:

    allowed = normalize_countries(countries)
    core_http = {MONOSANS_HTTP, HPROXY_HTTP}
    core_socks5 = {MONOSANS_SOCKS5, HPROXY_SOCKS5}
    mixed = set(MIXED_SOURCES)
    secondary_http = set(HTTP_SOURCES) | mixed | {url.strip() for url in extra_http_urls if url.strip()}
    secondary_socks5 = set(SOCKS5_SOURCES) | mixed | {url.strip() for url in extra_socks5_urls if url.strip()}
    for country in sorted(allowed):
        lower, upper = country.lower(), country.upper()
        shared_core = (
            PROXIFLY_COUNTRY.format(country=upper),
            FUSIONPROXIES_COUNTRY.format(country=upper),
        )
        core_http.update((PROXYSCRAPE_URL.format(country=lower, protocol=ProxyProtocol.HTTP.value), *shared_core))
        core_socks5.update((PROXYSCRAPE_URL.format(country=lower, protocol=ProxyProtocol.SOCKS5.value), *shared_core))

        shared_secondary = (
            MAXIMILIANFEIX_COUNTRY.format(country=lower),
            ADVFP_COUNTRY_URL.format(country=lower),
            PROXYCHECK_COUNTRY_URL.format(country=upper),
        )
        secondary_http.update(
            (PROXMINT_COUNTRY_URL.format(country=lower, protocol=ProxyProtocol.HTTP.value), *shared_secondary)
        )
        secondary_socks5.update(
            (PROXMINT_COUNTRY_URL.format(country=lower, protocol=ProxyProtocol.SOCKS5.value), *shared_secondary)
        )

    if cooled_down_urls:
        core_http.difference_update(cooled_down_urls)
        core_socks5.difference_update(cooled_down_urls)
        secondary_http.difference_update(cooled_down_urls)
        secondary_socks5.difference_update(cooled_down_urls)
    return {
        "http": select_sources(
            core_http, secondary_http, max_sources=max_sources_per_cycle, cycle_index=cycle_index, scores=scores
        ),
        "socks5": select_sources(
            core_socks5, secondary_socks5, max_sources=max_sources_per_cycle, cycle_index=cycle_index, scores=scores
        ),
    }
