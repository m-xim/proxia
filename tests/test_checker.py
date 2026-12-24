import asyncio
import json
import tomllib
from pathlib import Path
from unittest.mock import Mock

import pytest
import zapros
from factories import make_scraped_item as make_item

from proxia.classification.rules import ClassificationRules
from proxia.models import GeoInfo, ProxyAddress, ProxyProtocol
from proxia.settings import CheckerSettings
from proxia.sources.feeds import (
    SourceFetchResult,
    TextListFeed,
    extract_global_proxies,
    extract_structured_json_proxies,
)
from proxia.sources.parsing import parse_proxy_payload
from proxia.sources.psc import (
    ProxyScraperCheckerAdapter,
    build_sources,
    candidate_rank_key,
    render_checker_config,
)
from proxia.storage.repository import ProxyStorage


def test_render_checker_config_uses_countries_and_settings(tmp_path: Path) -> None:
    settings = CheckerSettings(
        work_dir=tmp_path,
        check_url="https://example.com/ip",
        timeout_s=8.0,
        connect_timeout_s=2.5,
        concurrency=64,
    )

    config = tomllib.loads(render_checker_config(settings, ["RU", "kz"]))

    assert config["checking"]["check_url"] == "https://example.com/ip"
    assert config["checking"]["max_concurrent_checks"] == 64
    assert config["checking"]["timeout"] == 8.0
    assert config["checking"]["connect_timeout"] == 2.5
    assert config["output"]["json"]["include_asn"] is True
    assert config["output"]["json"]["include_geolocation"] is True
    assert config["scraping"]["socks4"] == {"enabled": False, "urls": []}

    http_urls = config["scraping"]["http"]["urls"]
    socks_urls = config["scraping"]["socks5"]["urls"]
    assert any("country=ru&protocol=http" in url for url in http_urls)
    assert any("country=kz&protocol=http" in url for url in http_urls)
    assert any("country=ru&protocol=socks5" in url for url in socks_urls)
    assert any("country=kz&protocol=socks5" in url for url in socks_urls)
    assert any("monosans/proxy-list" in url for url in http_urls)
    assert any("TheSpeedX/PROXY-List" in url for url in http_urls)
    assert any("vakhov/fresh-proxy-list" in url for url in socks_urls)
    assert any("proxifly/free-proxy-list/main/proxies/countries/RU/data.txt" in url for url in http_urls)
    assert any("proxifly/free-proxy-list/main/proxies/countries/KZ/data.txt" in url for url in socks_urls)


def test_build_sources_falls_back_to_ru() -> None:
    sources = build_sources([])

    assert any("country=ru&protocol=http" in url for url in sources["http"])
    assert any("country=ru&protocol=socks5" in url for url in sources["socks5"])
    assert len(sources["http"]) >= 25
    assert len(sources["socks5"]) >= 18


def test_parse_proxy_payload_filters_and_maps_fields() -> None:
    payload = [
        make_item(),
        make_item(
            protocol="socks5",
            host="5.6.7.9",
            port=1080,
            exit_ip="5.6.7.10",
            username="user",
            password="secret",
            timeout=0.5,
            asn={"autonomous_system_number": 9009, "autonomous_system_organization": "Hetzner Online"},
        ),
        make_item(protocol="socks4", host="5.6.7.11"),
        make_item(geolocation={"country": {"iso_code": "DE"}}),
        make_item(host="127.0.0.1"),
        make_item(geolocation=None),
    ]

    result = parse_proxy_payload(payload, countries=["RU"], source="proxy-scraper-checker")

    assert [item.proxy for item in result] == [
        ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080),
        ProxyAddress(ProxyProtocol.SOCKS5, "5.6.7.9", 1080, "user", "secret"),
    ]
    first = result[0]
    assert first.source == "proxy-scraper-checker"
    assert first.exit_ip == "5.6.7.8"
    assert first.latency_ms == 250.0
    assert first.geo == GeoInfo(
        country_code="RU",
        isp="MTS PJSC Mobile",
        org="MTS PJSC Mobile",
        asn="AS12345",
        hosting=False,
        mobile=True,
    )
    second = result[1]
    assert second.proxy.password == "secret"
    assert second.geo.hosting is True
    assert second.geo.mobile is False
    assert "secret" not in str(second.proxy)


def test_parse_proxy_payload_supports_other_countries_and_dedupes() -> None:
    kz = make_item(geolocation={"country": {"iso_code": "KZ"}})
    result = parse_proxy_payload([kz], countries=["KZ"], source="test")
    assert len(result) == 1
    assert result[0].geo.country_code == "KZ"

    duplicates = [make_item(timeout=0.5), make_item(timeout=0.1)]
    deduped = parse_proxy_payload(duplicates, countries=["RU"], source="test")
    assert len(deduped) == 1
    assert deduped[0].latency_ms == 100.0

    assert parse_proxy_payload({"not": "a list"}, countries=["RU"], source="test") == []


@pytest.mark.asyncio
async def test_proxy_scraper_checker_runs_binary_and_reads_output(tmp_path: Path) -> None:
    payload = json.dumps([make_item()])
    fake = tmp_path / "fake-checker"
    fake.write_text(
        f"#!/bin/sh\nset -e\nmkdir -p out\ncat > out/proxies.json <<'JSON'\n{payload}\nJSON\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    work_dir = tmp_path / "work"
    checker = ProxyScraperCheckerAdapter(
        CheckerSettings(binary=str(fake), work_dir=work_dir),
        countries=("RU",),
    )

    result = await checker.collect()

    assert [item.proxy for item in result] == [ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080)]
    config = tomllib.loads((work_dir / "config.toml").read_text(encoding="utf-8"))
    assert config["checking"]["check_url"]
    assert any("country=ru&protocol=http" in url for url in config["scraping"]["http"]["urls"])


@pytest.mark.asyncio
async def test_proxy_scraper_checker_raises_on_failed_process(tmp_path: Path) -> None:
    fake = tmp_path / "broken-checker"
    fake.write_text("#!/bin/sh\necho boom >&2\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    checker = ProxyScraperCheckerAdapter(
        CheckerSettings(binary=str(fake), work_dir=tmp_path / "work"),
        countries=("RU",),
    )

    with pytest.raises(RuntimeError, match="exited with code 1"):
        await checker.collect()


def test_extract_global_proxies_filters_private_and_invalid() -> None:
    raw = """
    127.0.0.1:8080
    192.168.1.1:3128
    5.6.7.8:99999
    5.6.7.8:8080
    socks5://5.6.7.9:1080
    """
    extracted = extract_global_proxies(raw, default_protocol=ProxyProtocol.HTTP)
    assert extracted == [
        (ProxyProtocol.HTTP, "5.6.7.8:8080"),
        (ProxyProtocol.SOCKS5, "5.6.7.9:1080"),
    ]


def test_extract_global_proxies_parses_structured_json_api() -> None:
    raw = """
    {
      "data": [
        {"ip": "89.208.34.183", "port": "1080", "protocols": ["socks5"]},
        {"ip": "1.2.3.4", "port": 8080, "protocols": ["http", "https"]},
        {"ip": "5.6.7.8", "port": "4145", "protocols": ["socks4"]},
        {"ip": "127.0.0.1", "port": "1080", "protocols": ["socks5"]},
        {"ip": "9.10.11.12", "port": "3128"}
      ]
    }
    """
    extracted = extract_global_proxies(raw, default_protocol=ProxyProtocol.HTTP)
    assert extracted == [
        (ProxyProtocol.SOCKS5, "89.208.34.183:1080"),
        (ProxyProtocol.HTTP, "1.2.3.4:8080"),
        (ProxyProtocol.HTTP, "9.10.11.12:3128"),
    ]


def test_build_sources_respects_max_sources_and_scores() -> None:
    extra = ("https://top.example/http.txt", "https://mid.example/http.txt")
    sources = build_sources(
        ["RU"],
        extra_http_urls=extra,
        max_sources_per_cycle=8,
        cycle_index=0,
        scores={"https://top.example/http.txt": 500.0, "https://mid.example/http.txt": 0.1},
    )
    assert len(sources["http"]) == 8
    assert "https://top.example/http.txt" in sources["http"]


class _StubFeed:
    name = "stub-feed"

    def __init__(self, items: list[SourceFetchResult]) -> None:
        self._items = items

    async def fetch(self, client, semaphore, *, countries, max_sources_per_cycle, cycle_index, scores):  # noqa: ARG002
        return list(self._items)


@pytest.mark.asyncio
async def test_proxy_scraper_checker_merges_custom_feeds(tmp_path: Path, storage: ProxyStorage) -> None:
    payload = json.dumps([make_item(host="5.6.7.8", port=8080)])
    fake = tmp_path / "fake-checker"
    fake.write_text(
        f"#!/bin/sh\nset -e\nmkdir -p out\ncat > out/proxies.json <<'JSON'\n{payload}\nJSON\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)

    feed = _StubFeed(
        [
            SourceFetchResult(
                url="https://geonode.example/page=1",
                expected_protocol=ProxyProtocol.HTTP,
                ok=True,
                candidates=((ProxyProtocol.HTTP, "5.6.7.8:8080"), (ProxyProtocol.SOCKS5, "5.6.7.9:1080")),
            ),
        ]
    )
    work_dir = tmp_path / "work"
    checker = ProxyScraperCheckerAdapter(
        CheckerSettings(binary=str(fake), work_dir=work_dir),
        countries=("RU",),
        storage=storage,
        feeds=(feed,),
    )
    result = await checker.collect()
    assert [item.proxy for item in result] == [ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080)]
    assert "5.6.7.8:8080" in (work_dir / "sources" / "http.txt").read_text(encoding="utf-8")
    assert "5.6.7.9:1080" in (work_dir / "sources" / "socks5.txt").read_text(encoding="utf-8")
    scores = await storage.get_source_scores()
    assert "https://geonode.example/page=1" in scores


@pytest.mark.asyncio
async def test_text_list_feed_deduplicates_shared_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    body = b"http://5.6.7.8:8080\nsocks5://5.6.7.9:1080\n"

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal calls
        calls += 1
        await reader.readuntil(b"\r\n\r\n")
        writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    shared_url = f"http://127.0.0.1:{port}/shared.txt"
    monkeypatch.setattr(
        "proxia.sources.feeds.build_sources",
        lambda *_args, **_kwargs: {"http": (shared_url,), "socks5": (shared_url,)},
    )
    feed = TextListFeed()
    try:
        async with zapros.AsyncClient() as client:
            result = await feed.fetch(
                client,
                asyncio.Semaphore(4),
                countries=("RU",),
                max_sources_per_cycle=0,
                cycle_index=0,
                scores={},
            )
    finally:
        server.close()
        await server.wait_closed()

    assert calls == 1
    assert len(result) == 2
    assert result[0].candidates == result[1].candidates


def test_candidate_rank_key_prioritizes_country_and_residential_via_mmdb() -> None:
    mmdb_data = {
        "1.1.1.1": {"country": {"iso_code": "US"}, "proxy": {"is_hosting": False}},
        "2.2.2.2": {"country": {"iso_code": "RU"}, "proxy": {"is_hosting": True}},
        "3.3.3.3": {"country": {"iso_code": "RU"}, "proxy": {"is_hosting": False}},
    }
    merged = Mock()
    merged.get.side_effect = mmdb_data.get
    hints: dict[str, tuple[str, bool]] = {}
    rules = ClassificationRules()
    allowed = frozenset({"RU"})
    candidates = [
        ("1.1.1.1:8080", 10.0),  # Foreign US, high source score
        ("2.2.2.2:8080", 5.0),  # RU hosting
        ("3.3.3.3:8080", 1.0),  # RU residential, lower source score
        ("3.3.3.3:8081", 1.0),  # Same IP cached
        ("4.4.4.4:8080", float("inf")),  # known_live
    ]
    ordered = sorted(
        candidates,
        key=lambda pair: candidate_rank_key(
            pair[0],
            pair[1],
            allowed_countries=allowed,
            hints=hints,
            openasn_reader=None,
            merged_reader=merged,
            rules=rules,
        ),
    )
    assert [hp for hp, _ in ordered] == [
        "4.4.4.4:8080",
        "3.3.3.3:8080",
        "3.3.3.3:8081",
        "2.2.2.2:8080",
        "1.1.1.1:8080",
    ]
    assert merged.get.call_count == 3  # 3.3.3.3 looked up once and cached


def test_extract_structured_json_proxies_supports_rows_format() -> None:
    payload = (
        '{"rows": [{"ip": "8.8.8.8", "port": 8080, "protocol": "http"},'
        ' {"ip": "1.1.1.1", "port": 1080, "protocol": "socks5"}]}'
    )
    extracted = extract_structured_json_proxies(payload, default_protocol=ProxyProtocol.HTTP)
    assert extracted == [
        (ProxyProtocol.HTTP, "8.8.8.8:8080"),
        (ProxyProtocol.SOCKS5, "1.1.1.1:1080"),
    ]
