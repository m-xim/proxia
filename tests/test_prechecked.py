import asyncio
import json

import pytest
from factories import make_scraped_item as make_item
from factories import make_validated

from proxia.models import ProxyAddress, ProxyProtocol, ValidatedProxy
from proxia.settings import PrecheckedSettings
from proxia.sources.base import AdapterError, CompositeAdapter
from proxia.sources.prechecked import PrecheckedListAdapter


async def serve_json(payload: object, status: str = "200 OK") -> tuple[asyncio.Server, str]:
    body = json.dumps(payload).encode()

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}/proxies.json"


@pytest.mark.asyncio
async def test_prechecked_adapter_fetches_filters_and_parses() -> None:
    server, url = await serve_json(
        [
            make_item("5.6.7.8"),
            make_item("5.6.7.9", protocol="socks5", port=1080, timeout=0.5),
            make_item("5.6.7.10", country="DE"),
        ]
    )
    try:
        adapter = PrecheckedListAdapter(PrecheckedSettings(url=url), countries=("RU",))
        result = await adapter.collect()
    finally:
        server.close()
        await server.wait_closed()

    assert [item.proxy for item in result] == [
        ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080),
        ProxyAddress(ProxyProtocol.SOCKS5, "5.6.7.9", 1080),
    ]
    assert all(item.source == "monosans-proxy-list" for item in result)
    assert result[0].geo.country_code == "RU"
    assert result[0].latency_ms == 250.0


@pytest.mark.asyncio
async def test_prechecked_adapter_raises_on_http_error() -> None:
    server, url = await serve_json({"error": "boom"}, status="500 Internal Server Error")
    try:
        adapter = PrecheckedListAdapter(PrecheckedSettings(url=url), countries=("RU",))
        with pytest.raises(AdapterError, match="HTTP 500"):
            await adapter.collect()
    finally:
        server.close()
        await server.wait_closed()


class FakeAdapter:
    def __init__(
        self,
        name: str,
        result: list[ValidatedProxy] | Exception,
        *,
        close_error: Exception | None = None,
    ) -> None:
        self.name = name
        self.result = result
        self.close_error = close_error
        self.closed = False

    async def collect(self) -> list[ValidatedProxy]:
        if isinstance(self.result, Exception):
            raise self.result
        return list(self.result)

    async def aclose(self) -> None:
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


@pytest.mark.asyncio
async def test_composite_merges_adapters_and_keeps_primary_duplicate() -> None:
    primary = make_validated("5.6.7.8", latency=200.0)
    duplicate = make_validated("5.6.7.8", latency=10.0)
    secondary = make_validated("5.6.7.9", latency=50.0)
    composite = CompositeAdapter(
        [
            FakeAdapter("primary", [primary]),
            FakeAdapter("secondary", [duplicate, secondary]),
        ]
    )

    result = await composite.collect()

    by_host = {item.proxy.host: item for item in result}
    assert set(by_host) == {"5.6.7.8", "5.6.7.9"}
    assert by_host["5.6.7.8"].latency_ms == 200.0
    assert by_host["5.6.7.9"].latency_ms == 50.0


@pytest.mark.asyncio
async def test_composite_uses_surviving_adapter_and_fails_when_all_broken() -> None:
    composite = CompositeAdapter(
        [
            FakeAdapter("broken", RuntimeError("down")),
            FakeAdapter("working", [make_validated("5.6.7.9")]),
        ]
    )
    result = await composite.collect()
    assert [item.proxy.host for item in result] == ["5.6.7.9"]

    all_broken = CompositeAdapter(
        [
            FakeAdapter("first", RuntimeError("first down")),
            FakeAdapter("second", AdapterError("second down")),
        ]
    )
    with pytest.raises(AdapterError, match="all proxy adapters failed"):
        await all_broken.collect()


def test_composite_requires_adapters() -> None:
    with pytest.raises(ValueError, match="at least one adapter"):
        CompositeAdapter([])


@pytest.mark.asyncio
async def test_composite_aclose_closes_all_adapters_even_on_error() -> None:
    first = FakeAdapter("first", [], close_error=RuntimeError("boom"))
    second = FakeAdapter("second", [])
    composite = CompositeAdapter([first, second])

    with pytest.raises(RuntimeError, match="boom"):
        await composite.aclose()

    assert first.closed is True
    assert second.closed is True


@pytest.mark.asyncio
async def test_prechecked_adapter_uses_etag_and_304_cache() -> None:
    request_headers: list[str] = []
    body = json.dumps([make_item("5.6.7.8")]).encode()

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raw = await reader.readuntil(b"\r\n\r\n")
        text = raw.decode("latin-1")
        request_headers.append(text)
        if 'If-None-Match: "v1"' in text:
            writer.write(b'HTTP/1.1 304 Not Modified\r\nETag: "v1"\r\nConnection: close\r\n\r\n')
        else:
            writer.write(
                f'HTTP/1.1 200 OK\r\nETag: "v1"\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode()
                + body
            )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}/proxies.json"
    try:
        adapter = PrecheckedListAdapter(PrecheckedSettings(url=url), countries=("RU",))
        first = await adapter.collect()
        second = await adapter.collect()
        await adapter.aclose()
    finally:
        server.close()
        await server.wait_closed()

    assert len(first) == 1
    assert second == first
    assert len(request_headers) == 2
    assert 'if-none-match: "v1"' in request_headers[1].lower()
