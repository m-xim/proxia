from __future__ import annotations

import asyncio
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Protocol

import zapros

from proxia.models import ProxyProtocol

DEFAULT_RATE_LIMIT_COOLDOWN_S = 300.0
MAX_RATE_LIMIT_COOLDOWN_S = 3600.0


@dataclass(frozen=True, slots=True)
class SourceFetchResult:
    url: str
    expected_protocol: ProxyProtocol
    ok: bool
    candidates: tuple[tuple[ProxyProtocol, str], ...]
    retry_after_s: float | None = None


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    url: str
    ok: bool
    body: str
    retry_after_s: float | None = None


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
        cooled_down_urls: AbstractSet[str] = frozenset(),
    ) -> list[SourceFetchResult]: ...


def parse_retry_after(headers: Mapping[str, str], *, default_s: float = DEFAULT_RATE_LIMIT_COOLDOWN_S) -> float:
    raw = ""
    for key, value in headers.items():
        if key.lower() == "retry-after":
            raw = value.strip()
            break
    if not raw:
        return default_s
    try:
        delay = float(raw)
    except ValueError:
        try:
            target = parsedate_to_datetime(raw)
        except TypeError, ValueError:
            return default_s
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        delay = (target - datetime.now(tz=UTC)).total_seconds()
    return max(1.0, min(MAX_RATE_LIMIT_COOLDOWN_S, delay))


async def fetch_source_outcome(client: zapros.AsyncClient, semaphore: asyncio.Semaphore, url: str) -> FetchOutcome:
    async with semaphore:
        if not url.startswith(("http://", "https://")):
            try:
                return FetchOutcome(url=url, ok=True, body=Path(url).read_text(encoding="utf-8", errors="replace"))  # noqa: ASYNC240
            except OSError:
                return FetchOutcome(url=url, ok=False, body="")
        try:
            response = await client.get(url, context={"timeouts": {"total": 10.0}})
            status = response.status
            await response.aread()
        except zapros.ZaprosError, OSError:
            return FetchOutcome(url=url, ok=False, body="")
        if status == 429:
            return FetchOutcome(url=url, ok=False, body="", retry_after_s=parse_retry_after(response.headers))
        return (
            FetchOutcome(url=url, ok=True, body=response.text)
            if status == 200
            else FetchOutcome(url=url, ok=False, body="")
        )


async def fetch_source_text(
    client: zapros.AsyncClient, semaphore: asyncio.Semaphore, url: str
) -> tuple[str, bool, str]:
    outcome = await fetch_source_outcome(client, semaphore, url)
    return outcome.url, outcome.ok, outcome.body
