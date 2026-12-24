from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import cycle, islice
from pathlib import Path
from typing import Annotated, Protocol

import zapros
from pydantic import AliasChoices, BaseModel, BeforeValidator, Field, ValidationError, field_validator

from proxia.models import ProxyProtocol
from proxia.sources.catalog import (
    FUSIONPROXIES_COUNTRY,
    HPROXY_HTTP,
    HPROXY_SOCKS5,
    HTTP_SOURCES,
    MIXED_SOURCES,
    MONOSANS_HTTP,
    MONOSANS_SOCKS5,
    PROXIFLY_COUNTRY,
    PROXYSCRAPE_URL,
    SOCKS5_SOURCES,
)
from proxia.sources.parsing import normalize_countries, strip_text

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36"
)

HOST_PORT_RE = re.compile(
    r"(?:(?P<scheme>https?|socks(?:4|5h?)?)://)?(?P<host>(?:\d{1,3}\.){3}\d{1,3}):(?P<port>\d{1,5})\b",
    re.IGNORECASE,
)

_PROTOCOL_ALIASES: dict[str, ProxyProtocol] = {
    "http": ProxyProtocol.HTTP,
    "https": ProxyProtocol.HTTP,
    "socks": ProxyProtocol.SOCKS5,
    "socks5": ProxyProtocol.SOCKS5,
    "socks5h": ProxyProtocol.SOCKS5,
}


def _global_ipv4(value: object) -> str:
    addr = ipaddress.IPv4Address(strip_text(value))
    if not addr.is_global:
        raise ValueError("IP address is not global")
    return str(addr)


GlobalIPv4 = Annotated[str, BeforeValidator(_global_ipv4)]


class _RawEndpoint(BaseModel):
    host: GlobalIPv4
    port: int = Field(ge=1, le=65535)


class _StructuredProxyItem(_RawEndpoint):
    host: GlobalIPv4 = Field(validation_alias=AliasChoices("ip", "host"))
    protocols: list[str] = Field(default_factory=list, validation_alias=AliasChoices("protocols", "protocol"))

    @field_validator("protocols", mode="before")
    @classmethod
    def _normalize_protocols(cls, value: object) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, Iterable) and not isinstance(value, (bytes, bytearray, Mapping)):
            return [item for item in value if isinstance(item, str)]
        return []


class _ProxyEnvelope(BaseModel):
    records: list[object] = Field(validation_alias=AliasChoices("data", "rows"))


@dataclass(frozen=True, slots=True)
class SourceFetchResult:
    url: str
    expected_protocol: ProxyProtocol
    ok: bool
    candidates: tuple[tuple[ProxyProtocol, str], ...]


class CandidateFeed(Protocol):
    name: str

    async def fetch(
        self,
        client: zapros.AsyncClient,
        semaphore: asyncio.Semaphore,
        *,
        countries: tuple[str, ...],
        max_sources_per_cycle: int,
        cycle_index: int,
        scores: Mapping[str, float],
    ) -> list[SourceFetchResult]: ...


def _validate_ipv4_port(host: object, port: object) -> str | None:
    try:
        endpoint = _RawEndpoint.model_validate({"host": host, "port": port})
    except ValidationError:
        return None
    return f"{endpoint.host}:{endpoint.port}"


def extract_structured_json_proxies(text: str, *, default_protocol: ProxyProtocol) -> list[tuple[ProxyProtocol, str]]:
    stripped = text.lstrip()
    if not stripped.startswith(("{", "[")):
        return []
    try:
        payload = json.loads(stripped)
    except ValueError:
        return []

    if isinstance(payload, list):
        records: list[object] = payload
    else:
        try:
            records = _ProxyEnvelope.model_validate(payload).records
        except ValidationError:
            return []

    results: list[tuple[ProxyProtocol, str]] = []
    for raw_item in records:
        try:
            item = _StructuredProxyItem.model_validate(raw_item)
        except ValidationError:
            continue
        hp = f"{item.host}:{item.port}"
        protos = (
            list(
                dict.fromkeys(p for r in item.protocols if (p := _PROTOCOL_ALIASES.get(r.strip().lower())) is not None)
            )
            if item.protocols
            else [default_protocol]
        )
        results.extend((proto, hp) for proto in protos)
    return results


def extract_global_proxies(text: str, *, default_protocol: ProxyProtocol) -> list[tuple[ProxyProtocol, str]]:
    if structured := extract_structured_json_proxies(text, default_protocol=default_protocol):
        return structured

    results: list[tuple[ProxyProtocol, str]] = []
    for match in HOST_PORT_RE.finditer(text):
        if (hp := _validate_ipv4_port(match.group("host"), match.group("port"))) is None:
            continue
        if raw_scheme := (match.group("scheme") or "").lower():
            if (proto := _PROTOCOL_ALIASES.get(raw_scheme)) is None:
                continue
        else:
            proto = default_protocol
        results.append((proto, hp))
    return results


def _rotate_pick(items: Sequence[str], count: int, cycle_index: int) -> list[str]:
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
        return tuple(sorted(core | set(_rotate_pick(ordered_secondary, slots, cycle_index))))

    ranked = sorted(ordered_secondary, key=lambda url: (-scores.get(url, 1.0), url))
    explore_slots = max(1, slots // 4) if slots > 1 and len(ranked) > slots else 0
    top_slots = min(slots - explore_slots, len(ranked))
    picked = set(ranked[:top_slots]) | set(_rotate_pick(ranked[top_slots:], explore_slots, cycle_index))
    return tuple(sorted(core | picked))


def build_sources(
    countries: Iterable[str],
    *,
    extra_http_urls: Iterable[str] = (),
    extra_socks5_urls: Iterable[str] = (),
    max_sources_per_cycle: int = 0,
    cycle_index: int = 0,
    scores: Mapping[str, float] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Select HTTP/SOCKS5 source URLs for the cycle."""
    allowed = normalize_countries(countries)
    core_http = {MONOSANS_HTTP, HPROXY_HTTP}
    core_socks5 = {MONOSANS_SOCKS5, HPROXY_SOCKS5}
    for country in sorted(allowed):
        lower, upper = country.lower(), country.upper()
        shared = (PROXIFLY_COUNTRY.format(country=upper), FUSIONPROXIES_COUNTRY.format(country=upper))
        core_http.update((PROXYSCRAPE_URL.format(country=lower, protocol=ProxyProtocol.HTTP.value), *shared))
        core_socks5.update((PROXYSCRAPE_URL.format(country=lower, protocol=ProxyProtocol.SOCKS5.value), *shared))

    mixed = set(MIXED_SOURCES)
    secondary_http = set(HTTP_SOURCES) | mixed | {url.strip() for url in extra_http_urls if url.strip()}
    secondary_socks5 = set(SOCKS5_SOURCES) | mixed | {url.strip() for url in extra_socks5_urls if url.strip()}
    return {
        "http": select_sources(
            core_http, secondary_http, max_sources=max_sources_per_cycle, cycle_index=cycle_index, scores=scores
        ),
        "socks5": select_sources(
            core_socks5, secondary_socks5, max_sources=max_sources_per_cycle, cycle_index=cycle_index, scores=scores
        ),
    }


async def fetch_source_text(
    client: zapros.AsyncClient, semaphore: asyncio.Semaphore, url: str
) -> tuple[str, bool, str]:
    async with semaphore:
        if not url.startswith(("http://", "https://")):
            try:
                return url, True, Path(url).read_text(encoding="utf-8", errors="replace")  # noqa: ASYNC240
            except OSError:
                return url, False, ""
        try:
            response = await client.get(url, headers={"User-Agent": USER_AGENT}, context={"timeouts": {"total": 10.0}})
            status = response.status
            await response.aread()
        except zapros.ZaprosError, OSError:
            return url, False, ""
        else:
            return (url, True, response.text) if status == 200 else (url, False, "")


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
    ) -> list[SourceFetchResult]:
        selected = build_sources(
            countries,
            extra_http_urls=self.extra_http_urls,
            extra_socks5_urls=self.extra_socks5_urls,
            max_sources_per_cycle=max_sources_per_cycle,
            cycle_index=cycle_index,
            scores=scores,
        )
        jobs: list[tuple[ProxyProtocol, str]] = [
            *((ProxyProtocol.HTTP, url) for url in selected["http"]),
            *((ProxyProtocol.SOCKS5, url) for url in selected["socks5"]),
        ]
        unique_urls = list(dict.fromkeys(url for _, url in jobs))
        fetched = await asyncio.gather(*(fetch_source_text(client, semaphore, url) for url in unique_urls))
        by_url = {url: (ok, body) for url, ok, body in fetched}
        return [
            SourceFetchResult(
                url=url,
                expected_protocol=proto,
                ok=ok,
                candidates=tuple(extract_global_proxies(body, default_protocol=proto)) if ok and body else (),
            )
            for proto, url in jobs
            for ok, body in (by_url[url],)
        ]
