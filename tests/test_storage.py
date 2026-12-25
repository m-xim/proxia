import sqlite3
from pathlib import Path
from unittest.mock import Mock

import pytest
from factories import make_validated

from proxia.models import AnonymityLevel, ProxyProtocol, ValidatedProxy
from proxia.pool import ProxyPool
from proxia.storage.repository import MAX_CONSECUTIVE_FAILURES, SCHEMA_VERSION, ProxyStorage, SourceOutcome


def make_proxy(
    host: str = "5.6.7.8",
    *,
    protocol: ProxyProtocol = ProxyProtocol.HTTP,
    port: int = 8080,
    latency_ms: float = 120.0,
    hosting: bool = False,
) -> ValidatedProxy:
    return make_validated(
        host,
        latency_ms,
        protocol=protocol,
        port=port,
        source="proxy-scraper-checker",
        asn="AS12345",
        isp="MTS",
        org="MTS",
        hosting=hosting,
    )


@pytest.mark.asyncio
async def test_storage_source_scores_and_ema(storage: ProxyStorage) -> None:
    await storage.record_source_outcomes(
        [
            SourceOutcome(url="https://a.example/http.txt", protocol="http", ok=True, live_yield=10),
            SourceOutcome(url="https://b.example/http.txt", protocol="http", ok=False, live_yield=0),
        ],
        now=1000.0,
    )
    scores = await storage.get_source_scores()
    assert scores["https://a.example/http.txt"] == 10.0
    assert scores["https://b.example/http.txt"] == 0.5

    await storage.record_source_outcomes(
        [SourceOutcome(url="https://a.example/http.txt", protocol="http", ok=True, live_yield=0)],
        now=2000.0,
    )
    updated = await storage.get_source_scores()
    assert updated["https://a.example/http.txt"] == 7.0


@pytest.mark.asyncio
async def test_storage_sync_cycle_known_live_and_ttl_pruning(storage: ProxyStorage) -> None:
    p1 = make_proxy("5.6.7.8", latency_ms=100.0)
    p2 = make_proxy("5.6.7.9", protocol=ProxyProtocol.SOCKS5, port=1080, latency_ms=200.0, hosting=True)
    await storage.sync_cycle([p1, p2], now=1000.0, proxy_ttl_s=3600.0)

    known = await storage.load_known_live(now=1500.0, max_age_s=1000.0)
    assert known[ProxyProtocol.HTTP] == ["5.6.7.8:8080"]
    assert known[ProxyProtocol.SOCKS5] == ["5.6.7.9:1080"]

    restored = await storage.load_recent_validated(now=1500.0, max_age_s=1000.0)
    assert [item.proxy for item in restored] == [p1.proxy, p2.proxy]

    # p2 is missing in cycle 2, so its consecutive_failures becomes 1 and it drops from load_recent_validated
    await storage.sync_cycle([p1], now=2000.0, proxy_ttl_s=3600.0)
    restored_after = await storage.load_recent_validated(now=2000.0, max_age_s=3600.0)
    assert [item.proxy for item in restored_after] == [p1.proxy]
    # but p2 still stays in known_live for re-checking
    known_after = await storage.load_known_live(now=2000.0, max_age_s=3600.0)
    assert "5.6.7.9:1080" in known_after[ProxyProtocol.SOCKS5]

    # After TTL expires, p2 is pruned
    await storage.sync_cycle([p1], now=5000.0, proxy_ttl_s=2000.0)
    known_pruned = await storage.load_known_live(now=5000.0, max_age_s=2000.0)
    assert known_pruned[ProxyProtocol.SOCKS5] == []

    # Also test pruning by MAX_CONSECUTIVE_FAILURES
    for step in range(MAX_CONSECUTIVE_FAILURES):
        await storage.sync_cycle([], now=5100.0 + step, proxy_ttl_s=100000.0)
    assert await storage.load_known_live(now=5200.0, max_age_s=100000.0) == {
        ProxyProtocol.HTTP: [],
        ProxyProtocol.SOCKS5: [],
    }


@pytest.mark.asyncio
async def test_storage_save_and_load_full_pool_state(
    storage: ProxyStorage,
    make_pool: type[ProxyPool],
    mock_clock: Mock,
) -> None:
    pool = make_pool(clock=mock_clock)
    p1 = make_proxy("5.6.7.8", latency_ms=50.0)
    p2 = make_proxy("5.6.7.9", latency_ms=80.0)
    pool.replace([p1, p2])
    pool.set_anonymity(p1.proxy, AnonymityLevel.ELITE)
    pool.quarantine_domain(p1.proxy, "example.com", duration_s=300.0)
    pool.record_health(p2.proxy, healthy=False)

    await storage.sync_cycle([p1, p2], now=mock_clock.return_value, proxy_ttl_s=3600.0)
    await storage.save_pool_state(pool, now=mock_clock.return_value)

    snapshot = await storage.load_pool_state(now=mock_clock.return_value + 10.0, max_age_s=3600.0)
    mock_clock.return_value += 10.0
    restored = make_pool(clock=mock_clock)
    restored.restore_snapshot(
        snapshot.entries,
        snapshot.stability,
        snapshot.sources,
        domain_stability=snapshot.domain_stability,
        domain_quarantine=snapshot.domain_quarantine,
    )

    assert restored.entries[p1.proxy].anonymity is AnonymityLevel.ELITE
    assert restored.is_domain_quarantined(p1.proxy, "example.com")
    assert restored.stability[str(p2.proxy)].outcomes == (True, False)
    assert "proxy-scraper-checker" in restored.sources


@pytest.mark.asyncio
async def test_storage_resets_schema_when_user_version_changes(tmp_path: Path) -> None:
    db_path = tmp_path / "proxia.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE legacy_table (id INTEGER PRIMARY KEY)")
        conn.execute("PRAGMA user_version = 999")

    storage = ProxyStorage(db_path)
    await storage.initialize()
    try:
        with sqlite3.connect(db_path) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert version == SCHEMA_VERSION
        assert "legacy_table" not in tables
        assert "proxies" in tables
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_storage_source_rate_limit_cooldown_preserves_score(storage: ProxyStorage) -> None:
    url = "https://limited.example/proxies.json"
    await storage.record_source_outcomes(
        [SourceOutcome(url=url, protocol="http", ok=True, live_yield=20)],
        now=1000.0,
    )
    await storage.record_source_outcomes(
        [SourceOutcome(url=url, protocol="http", ok=False, live_yield=0, retry_after_s=300.0)],
        now=1100.0,
    )
    scores = await storage.get_source_scores()
    assert scores[url] == 20.0
    assert url in await storage.get_cooled_down_sources(now=1200.0)
    assert url not in await storage.get_cooled_down_sources(now=1500.0)

    await storage.record_source_outcomes(
        [SourceOutcome(url=url, protocol="http", ok=True, live_yield=10)],
        now=1500.0,
    )
    assert url not in await storage.get_cooled_down_sources(now=1500.0)
