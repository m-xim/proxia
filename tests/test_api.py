import asyncio
import base64
import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock
from urllib.parse import quote

import httpx
import pytest
import yaml
from dishka import Provider, Scope, make_async_container, provide
from factories import make_validated
from fastapi import FastAPI

from proxia.api.app import create_app
from proxia.api.service import ProxyService
from proxia.api.validator import CheckUrlValidator, JudgeValidator, ProxyValidator, classify_anonymity
from proxia.di import ProxiaProvider
from proxia.gateway.controller import MihomoConnection, MihomoController, MihomoProxyState, poll_mihomo_proxies_once
from proxia.models import AnonymityLevel, GeoInfo, Profile, ProxyAddress, ProxyProtocol, ValidatedProxy, build_proxy_url
from proxia.pool import ProxyPool
from proxia.settings import ApiSettings, CheckerSettings, UpdaterSettings

TEST_API_TOKEN = "test-api-token"
PROXY_A = ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080)
PROXY_B = ProxyAddress(ProxyProtocol.SOCKS5, "5.6.7.9", 1080, "user", "p@ss word")


def make_pool(*entries: ValidatedProxy, max_upstreams_per_profile: int = 30) -> ProxyPool:
    pool = ProxyPool(max_upstreams_per_profile=max_upstreams_per_profile)
    pool.replace(entries)
    return pool


async def healthy(_entry: ValidatedProxy) -> bool:
    return True


class _TestOverrideProvider(Provider):
    def __init__(
        self,
        *,
        pool: ProxyPool,
        validator: ProxyValidator,
        controller: MihomoController | None = None,
    ) -> None:
        super().__init__()
        self._pool = pool
        self._validator = validator
        self._controller = controller

    @provide(scope=Scope.APP, override=True)
    def provide_pool(self) -> ProxyPool:
        return self._pool

    @provide(scope=Scope.APP, override=True)
    def provide_validator(self) -> ProxyValidator:
        return self._validator

    @provide(scope=Scope.APP, override=True)
    def provide_controller(self) -> MihomoController | None:
        return self._controller


def make_app(
    pool: ProxyPool,
    *,
    countries: tuple[str, ...] = ("RU", "KZ"),
    validator: ProxyValidator | None = None,
    controller: MihomoController | None = None,
) -> FastAPI:
    settings = UpdaterSettings(
        countries=countries,
        api=ApiSettings(token=TEST_API_TOKEN),
        checker=CheckerSettings(check_url="https://ipv4.icanhazip.com", timeout_s=1.0),
    )
    container = make_async_container(
        ProxiaProvider(settings=settings),
        _TestOverrideProvider(pool=pool, validator=validator or healthy, controller=controller),
    )
    return create_app(settings=settings, container=container)


@asynccontextmanager
async def api_client(
    app: FastAPI,
    *,
    headers: dict[str, str] | None = None,
) -> AsyncGenerator[httpx.AsyncClient]:
    request_headers = {"Authorization": f"Bearer {TEST_API_TOKEN}"} if headers is None else headers
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://proxia",
                headers=request_headers,
            ) as client:
                yield client
    finally:
        await app.state.dishka_container.close()


def test_build_proxy_url_encodes_credentials() -> None:
    assert build_proxy_url(PROXY_A) == "http://5.6.7.8:8080"
    assert build_proxy_url(PROXY_B) == f"socks5://user:{quote('p@ss word', safe='')}@5.6.7.9:1080"
    assert build_proxy_url(ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080, "user", "")) == (
        "http://user@5.6.7.8:8080"
    )


@pytest.mark.asyncio
async def test_api_returns_proxy_pair_for_country_and_profile() -> None:
    pool = make_pool(
        make_validated(PROXY_A, 50.0, hosting=False, mobile=False),
        make_validated(PROXY_B, 100.0, hosting=False, mobile=True),
        make_validated(ProxyAddress(ProxyProtocol.HTTP, "5.6.7.10", 8080), 10.0, country="KZ"),
    )
    async with api_client(make_app(pool)) as client:
        response = await client.get("/v1/proxy", params={"country": "RU", "profile": "best"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        payload = response.json()
        assert payload["proxy"] == "http://5.6.7.8:8080"
        assert payload["protocol"] == "http"
        assert payload["country"] == "RU"
        assert payload["profile"] == "best"
        assert payload["host"] == "5.6.7.8"
        assert payload["port"] == 8080

        response = await client.get("/v1/proxy", params={"country": "RU", "profile": "mobile"})
        assert response.status_code == 200
        payload = response.json()
        assert payload["proxy"].startswith("socks5://user:")
        assert payload["protocol"] == "socks5"
        assert payload["profile"] == "mobile"
        assert payload["username"] == "user"
        assert payload["password"] == "p@ss word"
        assert payload["mobile"] is True

        response = await client.get("/v1/proxy", params={"country": "KZ"})
        assert response.status_code == 200
        assert response.json()["proxy"] == "http://5.6.7.10:8080"

        response = await client.get("/v1/proxy")
        assert response.status_code == 200
        assert response.json()["country"] == "RU"


@pytest.mark.asyncio
async def test_api_validates_query_and_rejects_unknown_country() -> None:
    async with api_client(make_app(make_pool(make_validated(PROXY_A)))) as client:
        response = await client.get("/v1/proxy", params={"country": "DE"})
        assert response.status_code == 400
        assert response.json() == {"error": "country_not_allowed", "country": "DE", "countries": ["RU", "KZ"]}

        response = await client.get("/v1/proxy", params={"profile": "unknown"})
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_profile", "profile": "unknown"}

        response = await client.post("/v1/proxy")
        assert response.status_code == 405
        assert response.json() == {"error": "method_not_allowed"}

        response = await client.get("/unknown")
        assert response.status_code == 404
        assert response.json() == {"error": "not_found"}

        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "live": 1}


@pytest.mark.asyncio
async def test_api_filters_unhealthy_and_excluded_entries() -> None:
    pool = make_pool(make_validated(PROXY_A, 10.0), make_validated(PROXY_B, 20.0))
    checked: list[ProxyAddress] = []

    async def validator(entry: ValidatedProxy) -> bool:
        checked.append(entry.proxy)
        return entry.proxy != PROXY_A

    async with api_client(make_app(pool, validator=validator)) as client:
        response = await client.get("/v1/proxy", params={"exclude": "5.6.7.9:1080"})
        assert response.status_code == 503
        assert response.json() == {
            "error": "no_proxy",
            "country": "RU",
            "profile": "best",
            "exclude": ["5.6.7.9:1080"],
        }

        response = await client.get("/v1/proxy")
        assert response.status_code == 200
        assert response.json()["host"] == "5.6.7.9"
        assert checked == [PROXY_A, PROXY_B]

        response = await client.get("/v1/proxy", params={"exclude": "5.6.7.9:1080"})
        assert response.status_code == 503
        response = await client.get("/healthz")
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_api_healthz_empty_pool_is_503() -> None:
    async with api_client(make_app(make_pool())) as client:
        response = await client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "empty", "live": 0}


@pytest.mark.asyncio
async def test_proxy_service_caches_health_checks(mock_clock: Mock) -> None:
    mock_clock.return_value = 0.0
    validator = AsyncMock(return_value=False)

    service = ProxyService(
        pool=make_pool(make_validated(PROXY_A)),
        countries=("RU",),
        validator=validator,
        clock=mock_clock,
    )

    assert await service.select(country="RU", profile=Profile.BEST, exclude=set()) is None
    assert await service.select(country="RU", profile=Profile.BEST, exclude=set()) is None
    assert validator.await_count == 1

    mock_clock.return_value = 31.0
    assert await service.select(country="RU", profile=Profile.BEST, exclude=set()) is None
    assert validator.await_count == 2


@pytest.mark.asyncio
async def test_mihomo_provider_returns_yaml_with_ranked_candidates() -> None:
    checked: list[ProxyAddress] = []

    async def validator(entry: ValidatedProxy) -> bool:
        checked.append(entry.proxy)
        return True

    pool = make_pool(
        make_validated(PROXY_A, 50.0),
        make_validated(PROXY_B, 100.0, mobile=True),
        make_validated(ProxyAddress(ProxyProtocol.HTTP, "5.6.7.10", 8080), 10.0, hosting=True),
        make_validated(ProxyAddress(ProxyProtocol.HTTP, "5.6.7.11", 8080), 5.0, country="KZ"),
    )
    async with api_client(make_app(pool, validator=validator)) as client:
        response = await client.get("/v1/mihomo.yaml", params={"country": "RU", "profile": "best"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/yaml")
        assert response.headers["cache-control"] == "no-store"
        assert yaml.safe_load(response.text) == {
            "proxies": [
                {
                    "name": "proxia-RU-best-http-5.6.7.8-8080",
                    "type": "http",
                    "server": "5.6.7.8",
                    "port": 8080,
                },
                {
                    "name": "proxia-RU-best-socks5-5.6.7.9-1080",
                    "type": "socks5",
                    "server": "5.6.7.9",
                    "port": 1080,
                    "username": "user",
                    "password": "p@ss word",
                },
                {
                    "name": "proxia-RU-best-http-5.6.7.10-8080",
                    "type": "http",
                    "server": "5.6.7.10",
                    "port": 8080,
                },
            ]
        }
        assert checked == []

        response = await client.get("/v1/mihomo.yaml")
        assert response.status_code == 200
        assert len(yaml.safe_load(response.text)["proxies"]) == 3

        response = await client.get("/v1/mihomo.yaml", params={"profile": "mobile"})
        assert response.status_code == 200
        assert [item["name"] for item in yaml.safe_load(response.text)["proxies"]] == [
            "proxia-RU-mobile-socks5-5.6.7.9-1080"
        ]

        response = await client.get("/v1/mihomo.yaml", params={"profile": "residential"})
        assert response.status_code == 200
        assert {item["name"] for item in yaml.safe_load(response.text)["proxies"]} == {
            "proxia-RU-residential-http-5.6.7.8-8080",
        }

        response = await client.get("/v1/mihomo.yaml", params={"profile": "consumer"})
        assert response.status_code == 200
        assert {item["name"] for item in yaml.safe_load(response.text)["proxies"]} == {
            "proxia-RU-consumer-http-5.6.7.8-8080",
            "proxia-RU-consumer-socks5-5.6.7.9-1080",
        }

        response = await client.get("/v1/mihomo.yaml", params={"country": "KZ"})
        assert response.status_code == 200
        assert [item["server"] for item in yaml.safe_load(response.text)["proxies"]] == ["5.6.7.11"]
        assert checked == []


@pytest.mark.asyncio
async def test_mihomo_provider_validates_query_and_empty_pool() -> None:
    async with api_client(make_app(make_pool(make_validated(PROXY_A)))) as client:
        response = await client.get("/v1/mihomo.yaml", params={"country": "DE"})
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"error": "country_not_allowed", "country": "DE", "countries": ["RU", "KZ"]}

        response = await client.get("/v1/mihomo.yaml", params={"profile": "unknown"})
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_profile", "profile": "unknown"}

        response = await client.get("/v1/mihomo.yaml", params={"country": "KZ"})
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"error": "no_proxy", "country": "KZ", "profile": "best"}

    async with api_client(make_app(make_pool())) as client:
        response = await client.get("/v1/mihomo.yaml")
        assert response.status_code == 503
        assert response.json() == {"error": "no_proxy", "country": "RU", "profile": "best"}


@pytest.mark.asyncio
async def test_mihomo_provider_limits_entries_and_deduplicates_names() -> None:
    proxy_1 = ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080, "user1", "p@ss: # word")
    proxy_2 = ProxyAddress(ProxyProtocol.HTTP, "5.6.7.8", 8080, "user2", "pass2")
    pool = make_pool(
        make_validated(proxy_1, 1.0),
        make_validated(proxy_2, 2.0),
        make_validated(PROXY_A, 3.0),
        max_upstreams_per_profile=2,
    )
    async with api_client(make_app(pool)) as client:
        response = await client.get("/v1/mihomo.yaml")
    assert response.status_code == 200
    proxies = yaml.safe_load(response.text)["proxies"]
    assert [item["name"] for item in proxies] == [
        "proxia-RU-best-http-5.6.7.8-8080",
        "proxia-RU-best-http-5.6.7.8-8080-2",
    ]
    assert [item["username"] for item in proxies] == ["user1", "user2"]
    assert [item["password"] for item in proxies] == ["p@ss: # word", "pass2"]


@pytest.mark.asyncio
async def test_api_filters_by_protocol() -> None:
    pool = make_pool(
        make_validated(PROXY_A, 50.0, hosting=False),
        make_validated(PROXY_B, 100.0, hosting=False, mobile=True),
    )
    async with api_client(make_app(pool)) as client:
        response = await client.get("/v1/proxy", params={"protocol": "http"})
        assert response.status_code == 200
        assert response.json()["host"] == "5.6.7.8"

        response = await client.get("/v1/proxy", params={"protocol": "socks5"})
        assert response.status_code == 200
        assert response.json()["host"] == "5.6.7.9"
        assert response.json()["protocol"] == "socks5"

        response = await client.get("/v1/mihomo.yaml", params={"protocol": "socks5"})
        assert response.status_code == 200
        proxies = yaml.safe_load(response.text)["proxies"]
        assert [item["name"] for item in proxies] == ["proxia-RU-best-socks5-5.6.7.9-1080"]

        response = await client.get("/v1/mihomo.yaml", params={"protocol": "http"})
        assert response.status_code == 200
        proxies = yaml.safe_load(response.text)["proxies"]
        assert [item["name"] for item in proxies] == ["proxia-RU-best-http-5.6.7.8-8080"]

        response = await client.get("/v1/proxy", params={"protocol": "ftp"})
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_protocol", "protocol": "ftp"}

        response = await client.get("/v1/mihomo.yaml", params={"protocol": "ftp"})
        assert response.status_code == 400
        assert response.json() == {"error": "invalid_protocol", "protocol": "ftp"}

        response = await client.get("/v1/mihomo.yaml", params={"country": "KZ", "protocol": "http"})
        assert response.status_code == 503
        assert response.json() == {
            "error": "no_proxy",
            "country": "KZ",
            "profile": "best",
            "protocol": "http",
        }


@pytest.mark.asyncio
async def test_openapi_schema_documents_endpoints() -> None:
    async with api_client(make_app(make_pool())) as client:
        response = await client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert "/v1/proxy" in schema["paths"]
    assert "/v1/mihomo.yaml" in schema["paths"]
    assert "/healthz" in schema["paths"]
    assert "ProxyResponse" in schema["components"]["schemas"]
    assert "MihomoProvider" in schema["components"]["schemas"]
    provider_operation = schema["paths"]["/v1/mihomo.yaml"]["get"]
    success_content = provider_operation["responses"]["200"]["content"]
    assert success_content["application/yaml"]["schema"] == {"$ref": "#/components/schemas/MihomoProvider"}
    assert "application/json" in provider_operation["responses"]["400"]["content"]
    assert "application/json" in provider_operation["responses"]["503"]["content"]


@pytest.mark.asyncio
async def test_api_requires_auth_for_every_route_and_supports_browser_basic_auth() -> None:
    app = make_app(make_pool(make_validated(PROXY_A)))
    paths = ["/v1/proxy", "/v1/mihomo.yaml", "/healthz", "/openapi.json", "/docs", "/redoc"]
    async with api_client(app, headers={}) as client:
        for path in paths:
            response = await client.get(path)
            assert response.status_code == 401, path
            assert response.headers["www-authenticate"] == "Bearer"
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {"error": "unauthorized"}

        browser_response = await client.get("/docs", headers={"Accept": "text/html"})
        assert browser_response.status_code == 401
        assert browser_response.headers["www-authenticate"] == 'Basic realm="Proxia"'

        bad_basic = base64.b64encode(b"user:wrong-token").decode("ascii")
        for headers in (
            {"Authorization": "Bearer wrong-token"},
            {"Authorization": f"Basic {TEST_API_TOKEN}"},
            {"Authorization": f"Basic {bad_basic}"},
            {"Authorization": f"Bearer {TEST_API_TOKEN} extra"},
        ):
            response = await client.get("/v1/proxy", headers=headers)
            assert response.status_code == 401
            assert response.json() == {"error": "unauthorized"}

    basic_with_password = base64.b64encode(f"proxia:{TEST_API_TOKEN}".encode()).decode("ascii")
    basic_with_username = base64.b64encode(f"{TEST_API_TOKEN}:".encode()).decode("ascii")
    async with api_client(app, headers={"Authorization": f"Basic {basic_with_password}"}) as client:
        assert (await client.get("/docs")).status_code == 200
        assert (await client.get("/openapi.json")).status_code == 200
        assert (await client.get("/healthz")).status_code == 200

    async with api_client(app, headers={"Authorization": f"Basic {basic_with_username}"}) as client:
        assert (await client.get("/docs")).status_code == 200

    async with api_client(app, headers={}) as client:
        assert (await client.get("/v1/mihomo.yaml", params={"token": TEST_API_TOKEN})).status_code == 200
        assert (await client.get("/docs", params={"token": TEST_API_TOKEN})).status_code == 200
        assert (await client.get("/docs", params={"token": "wrong"})).status_code == 401

    async with api_client(app) as client:
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/docs")).status_code == 200


def test_create_app_rejects_missing_api_token() -> None:
    settings = UpdaterSettings(api=ApiSettings(token=""))
    container = make_async_container(ProxiaProvider(settings=settings))
    with pytest.raises(ValueError, match="PROXIA_API_TOKEN"):
        create_app(settings=settings, container=container)


@pytest.mark.asyncio
async def test_check_url_validator_sends_decoded_proxy_credentials() -> None:
    proxy = ProxyAddress(ProxyProtocol.HTTP, "127.0.0.1", 1, "user", "p@ss:/% word")
    expected_auth = "Basic " + base64.b64encode(b"user:p@ss:/% word").decode()
    received: list[str] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raw = await reader.readuntil(b"\r\n\r\n")
        headers = raw.decode("latin1")
        auth_line = next(
            (line for line in headers.split("\r\n") if line.lower().startswith("proxy-authorization:")),
            "",
        )
        received.append(auth_line.partition(":")[2].strip())
        body = b"5.6.7.8\n"
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    proxy = ProxyAddress(ProxyProtocol.HTTP, "127.0.0.1", port, proxy.username, proxy.password)
    entry = ValidatedProxy(
        proxy=proxy,
        source="test",
        exit_ip="5.6.7.8",
        latency_ms=1.0,
        geo=GeoInfo(country_code="RU"),
    )
    try:
        validator = CheckUrlValidator(url=f"http://127.0.0.1:{port}/ip", timeout_s=1.0)
        assert await validator(entry) is True
    finally:
        server.close()
        await server.wait_closed()

    assert received == [expected_auth]


class FakeMihomoController:
    def __init__(self, connections=None, proxies=None) -> None:
        self.connections = list(connections or [])
        self.proxies = dict(proxies or {})
        self.closed_ids: list[str] = []
        self.updated_providers: list[str] = []

    async def get_connections(self):
        return list(self.connections)

    async def close_connection(self, connection_id: str) -> bool:
        self.closed_ids.append(connection_id)
        return True

    async def get_proxies(self):
        return dict(self.proxies)

    async def update_provider(self, provider_name: str) -> bool:
        self.updated_providers.append(provider_name)
        return True


@pytest.mark.asyncio
async def test_api_sticky_session_pins_and_rotates_on_death() -> None:
    pool = make_pool(make_validated(PROXY_A, 10.0), make_validated(PROXY_B, 50.0))
    dead: set[ProxyAddress] = set()

    async def validator(entry: ValidatedProxy) -> bool:
        return entry.proxy not in dead

    app = make_app(pool, validator=validator)
    async with api_client(app) as client:
        r1 = await client.get("/v1/proxy", params={"country": "RU", "session": "s1"})
        assert r1.status_code == 200
        assert r1.json()["proxy"] == "http://5.6.7.8:8080"

        # Even if PROXY_B becomes faster, session s1 stays pinned to PROXY_A.
        pool.replace([make_validated(PROXY_A, 200.0), make_validated(PROXY_B, 5.0)])
        r2 = await client.get("/v1/proxy", params={"country": "RU", "session": "s1"})
        assert r2.status_code == 200
        assert r2.json()["proxy"] == "http://5.6.7.8:8080"

        # When PROXY_A dies, session s1 rotates to PROXY_B and re-pins.
        dead.add(PROXY_A)
        pool.entries.pop(PROXY_A, None)
        r3 = await client.get("/v1/proxy", params={"country": "RU", "session": "s1"})
        assert r3.status_code == 200
        assert r3.json()["host"] == "5.6.7.9"


@pytest.mark.asyncio
async def test_api_domain_aware_selection_and_feedback_sync() -> None:
    pool = make_pool(make_validated(PROXY_A, 10.0), make_validated(PROXY_B, 50.0))
    controller = FakeMihomoController(
        connections=[
            MihomoConnection(
                id="conn-1",
                host="api.example.com",
                chains=("proxia-RU-best-http-5.6.7.8-8080", "RU-BEST"),
            )
        ],
        proxies={
            "proxia-RU-best-socks5-5.6.7.9-1080": MihomoProxyState(
                name="proxia-RU-best-socks5-5.6.7.9-1080",
                alive=False,
            )
        },
    )
    app = make_app(pool, countries=("RU",), validator=healthy, controller=controller)

    async with api_client(app) as client:
        # Feedback without proxy resolves via mihomo GET /connections, quarantines domain, closes conn, updates provider.
        fb = await client.post(
            "/v1/feedback",
            json={"domain": "https://Example.COM/login", "outcome": "blocked", "status_code": 403},
        )
        assert fb.status_code == 200
        data = fb.json()
        assert data["domain"] == "example.com"
        assert data["matched_proxies"] == [PROXY_A.key]
        assert data["closed_connections"] == 1
        assert "proxia-RU-best" in data["updated_providers"]
        assert controller.closed_ids == ["conn-1"]

        # GET /v1/proxy?domain=example.com skips quarantined PROXY_A and returns PROXY_B.
        res = await client.get("/v1/proxy", params={"country": "RU", "domain": "example.com"})
        assert res.status_code == 200
        assert res.json()["host"] == "5.6.7.9"

        # GET /v1/proxy without domain still prefers PROXY_A.
        res_general = await client.get("/v1/proxy", params={"country": "RU"})
        assert res_general.status_code == 200
        assert res_general.json()["host"] == "5.6.7.8"

    # Poller marks dead mihomo upstream in pool stability.
    dead_count = await poll_mihomo_proxies_once(pool, controller)
    assert dead_count == 1
    assert pool.stability[str(PROXY_B)].failures == 1


@pytest.mark.asyncio
async def test_judge_validator_classifies_anonymity_and_rejects_injection() -> None:
    assert classify_anonymity({"Host": "httpbin.org"}) is AnonymityLevel.ELITE
    assert classify_anonymity({"Via": "1.1 proxy"}) is AnonymityLevel.ANONYMOUS
    assert classify_anonymity({"X-Forwarded-For": "1.2.3.4"}, client_ip="1.2.3.4") is AnonymityLevel.TRANSPARENT

    mode = {"inject": False, "headers": {"Host": "127.0.0.1", "X-Forwarded-For": "9.9.9.9"}}

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        raw = await reader.readuntil(b"\r\n\r\n")
        first_line = raw.decode("latin1").split("\r\n", 1)[0]
        target = first_line.split(" ")[1]
        nonce = target.partition("nonce=")[2].partition("&")[0]
        if mode["inject"]:
            body = b"<html><script>alert(1)</script></html>"
        else:
            body = json.dumps(
                {
                    "args": {"nonce": nonce},
                    "origin": "127.0.0.1",
                    "headers": mode["headers"],
                }
            ).encode()
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n"
            + body
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    proxy = ProxyAddress(ProxyProtocol.HTTP, "127.0.0.1", port)
    entry = make_validated(proxy)
    pool = make_pool(entry)
    try:
        validator = JudgeValidator(
            url=f"http://127.0.0.1:{port}/get",
            timeout_s=1.0,
            client_ip="9.9.9.9",
            pool=pool,
        )
        assert await validator(entry) is True
        assert pool.entries[proxy].anonymity is AnonymityLevel.TRANSPARENT

        mode["inject"] = True
        assert await validator(entry) is False
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_judge_validator_uses_fallback_when_judge_unavailable() -> None:
    status_code = {"value": 429}

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        code = status_code["value"]
        writer.write(f"HTTP/1.1 {code} Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    entry = make_validated(ProxyAddress(ProxyProtocol.HTTP, "127.0.0.1", port))

    fallback_calls = 0

    async def fallback_ok(_entry: ValidatedProxy) -> bool:
        nonlocal fallback_calls
        fallback_calls += 1
        return True

    async def fallback_fail(_entry: ValidatedProxy) -> bool:
        return False

    try:
        validator = JudgeValidator(
            url=f"http://127.0.0.1:{port}/get",
            timeout_s=1.0,
            fallback=fallback_ok,
        )
        assert await validator(entry) is True
        assert fallback_calls == 1

        status_code["value"] = 503
        assert await validator(entry) is True
        assert fallback_calls == 2

        failing_validator = JudgeValidator(
            url=f"http://127.0.0.1:{port}/get",
            timeout_s=1.0,
            fallback=fallback_fail,
        )
        assert await failing_validator(entry) is False
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_api_filters_by_anonymity() -> None:
    pool = make_pool(
        make_validated(PROXY_A, 10.0),
        make_validated(PROXY_B, 20.0),
    )
    pool.set_anonymity(PROXY_A, AnonymityLevel.ANONYMOUS)
    pool.set_anonymity(PROXY_B, AnonymityLevel.ELITE)

    async with api_client(make_app(pool)) as client:
        response = await client.get("/v1/proxy", params={"anonymity": "elite"})
        assert response.status_code == 200
        assert response.json()["host"] == PROXY_B.host
        assert response.json()["anonymity"] == "elite"

        provider = await client.get("/v1/mihomo.yaml", params={"anonymity": "elite"})
        assert provider.status_code == 200
        assert [item["server"] for item in yaml.safe_load(provider.text)["proxies"]] == [PROXY_B.host]

        missing = await client.get("/v1/proxy", params={"anonymity": "transparent"})
        assert missing.status_code == 503
        assert missing.json()["anonymity"] == "transparent"


@pytest.mark.asyncio
async def test_clash_subscription_returns_full_flclash_config() -> None:
    pool = make_pool(make_validated(PROXY_A, 50.0))
    async with api_client(make_app(pool)) as client:
        response = await client.get(
            "/v1/clash.yaml",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "proxy.blackat.pro"},
        )

    assert response.status_code == 200
    parsed = yaml.safe_load(response.text)
    assert "proxia-ru-best" in parsed["proxy-providers"]
    assert "proxia-ru-consumer" in parsed["proxy-providers"]
    assert "proxia-ru-socks5" in parsed["proxy-providers"]
    assert (
        parsed["proxy-providers"]["proxia-ru-best"]["url"]
        == "https://proxy.blackat.pro/v1/mihomo.yaml?country=RU&profile=best"
    )
    assert parsed["proxy-providers"]["proxia-ru-best"]["header"] == {"Authorization": [f"Bearer {TEST_API_TOKEN}"]}
    assert parsed["rules"] == ["DOMAIN,proxy.blackat.pro,DIRECT", "MATCH,Proxia"]
