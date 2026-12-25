import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from proxia.gateway.config import build_gateway_config, gateway_routes, write_gateway_config
from proxia.models import GatewayStrategy
from proxia.settings import ApiSettings, GatewaySettings, UpdaterSettings

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"


def url_netloc(url: str) -> str:
    return urlsplit(url).netloc


TEST_API_TOKEN = "test-api-token"
TEST_GATEWAY_PASSWORD = "gateway-secret"


def gateway_settings(**overrides: Any) -> GatewaySettings:
    options: dict[str, Any] = {"password": TEST_GATEWAY_PASSWORD}
    options.update(overrides)
    return GatewaySettings(**options)


def config_for(*countries: str, gateway: GatewaySettings | None = None) -> dict[str, Any]:
    return build_gateway_config(
        countries or ("RU",),
        gateway=gateway or gateway_settings(),
        api=ApiSettings(token=TEST_API_TOKEN),
    )


def test_gateway_routes_cover_country_and_types_in_port_order() -> None:
    routes = gateway_routes(("RU", "KZ"))
    assert [(route.port, route.country, route.label, route.username) for route in routes] == [
        (7890, "RU", "best", "ru"),
        (7890, "RU", "residential", "ru-residential"),
        (7890, "RU", "mobile", "ru-mobile"),
        (7890, "RU", "consumer", "ru-consumer"),
        (7890, "RU", "datacenter", "ru-datacenter"),
        (7890, "RU", "http", "ru-http"),
        (7890, "RU", "socks5", "ru-socks5"),
        (7890, "KZ", "best", "kz"),
        (7890, "KZ", "residential", "kz-residential"),
        (7890, "KZ", "mobile", "kz-mobile"),
        (7890, "KZ", "consumer", "kz-consumer"),
        (7890, "KZ", "datacenter", "kz-datacenter"),
        (7890, "KZ", "http", "kz-http"),
        (7890, "KZ", "socks5", "kz-socks5"),
    ]
    assert len({route.provider for route in routes}) == 10
    assert len({route.group for route in routes}) == len(routes)
    assert {route.listener for route in routes} == {"in-proxia"}


def test_gateway_config_filters_by_country_profile_and_protocol() -> None:
    config = config_for("RU")
    assert config["mode"] == "rule"
    assert config["rules"] == [
        "IN-USER,ru,RU-BEST",
        "IN-USER,ru-residential,RU-RESIDENTIAL",
        "IN-USER,ru-mobile,RU-MOBILE",
        "IN-USER,ru-consumer,RU-CONSUMER",
        "IN-USER,ru-datacenter,RU-DATACENTER",
        "IN-USER,ru-http,RU-HTTP",
        "IN-USER,ru-socks5,RU-SOCKS5",
        "MATCH,REJECT",
    ]
    assert config["external-controller"] == "0.0.0.0:9090"

    providers = config["proxy-providers"]
    groups = {group["name"]: group for group in config["proxy-groups"]}
    listeners = {listener["port"]: listener for listener in config["listeners"]}

    expected_providers = {
        "proxia-RU-best": {"country": ["RU"], "profile": ["best"]},
        "proxia-RU-residential": {"country": ["RU"], "profile": ["residential"]},
        "proxia-RU-mobile": {"country": ["RU"], "profile": ["mobile"]},
        "proxia-RU-consumer": {"country": ["RU"], "profile": ["consumer"]},
        "proxia-RU-datacenter": {"country": ["RU"], "profile": ["datacenter"]},
    }
    assert set(providers) == set(expected_providers)
    for provider_name, expected_query in expected_providers.items():
        provider = providers[provider_name]
        parsed = urlsplit(provider["url"])
        assert parsed.scheme == "http"
        assert parsed.netloc == "proxia:8080"
        assert parsed.path == "/v1/mihomo.yaml"
        assert parse_qs(parsed.query) == expected_query
        assert provider["type"] == "http"
        assert provider["proxy"] == "DIRECT"
        assert provider["header"] == {"Authorization": [f"Bearer {TEST_API_TOKEN}"]}
        assert provider["path"] == f"/root/.config/mihomo/proxies/{provider_name}.yaml"
        assert 0 < provider["interval"] <= 900
        health_check = provider["health-check"]
        assert health_check["enable"] is True
        assert health_check["lazy"] is False
        assert health_check["expected-status"] == 204
        assert 0 < health_check["interval"] <= 60
        assert 0 < health_check["timeout"] <= 5000

    # (provider, protocol regex filter or None)
    expected_groups = {
        "RU-BEST": ("proxia-RU-best", None),
        "RU-RESIDENTIAL": ("proxia-RU-residential", None),
        "RU-MOBILE": ("proxia-RU-mobile", None),
        "RU-CONSUMER": ("proxia-RU-consumer", None),
        "RU-DATACENTER": ("proxia-RU-datacenter", None),
        "RU-HTTP": ("proxia-RU-best", "^proxia-RU-best-http-"),
        "RU-SOCKS5": ("proxia-RU-best", "^proxia-RU-best-socks5-"),
    }
    assert set(groups) == set(expected_groups)
    assert set(listeners) == {7890}

    for group_name, (provider_name, expected_filter) in expected_groups.items():
        group = groups[group_name]
        assert group["type"] == "fallback"
        assert group["use"] == [provider_name]
        assert group["empty-fallback"] == "REJECT"
        assert group["lazy"] is False
        assert group["expected-status"] == 204
        assert group["interval"] == 60
        assert group["timeout"] == 5000
        assert group["max-failed-times"] == 2
        assert "tolerance" not in group
        if expected_filter is None:
            assert "filter" not in group
        else:
            assert group["filter"] == expected_filter

    listener = listeners[7890]
    assert listener["name"] == "in-proxia"
    assert listener["type"] == "mixed"
    assert listener["listen"] == "0.0.0.0"  # noqa: S104
    assert "proxy" not in listener
    assert listener["users"] == [
        {"username": "ru", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-residential", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-mobile", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-consumer", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-datacenter", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-http", "password": TEST_GATEWAY_PASSWORD},
        {"username": "ru-socks5", "password": TEST_GATEWAY_PASSWORD},
    ]


def test_gateway_protocol_filters_match_provider_proxy_names() -> None:
    config = config_for("RU")
    groups = {group["name"]: group for group in config["proxy-groups"]}
    http_filter = re.compile(groups["RU-HTTP"]["filter"])
    socks_filter = re.compile(groups["RU-SOCKS5"]["filter"])
    names = [
        "proxia-RU-best-http-5.6.7.8-8080",
        "proxia-RU-best-socks5-5.6.7.9-1080",
        "proxia-RU-best-socks5-5.6.7.9-1080-2",
    ]
    assert [name for name in names if http_filter.search(name)] == [names[0]]
    assert [name for name in names if socks_filter.search(name)] == names[1:]


def test_gateway_config_for_multiple_countries_shares_port_and_routes_by_username() -> None:
    config = config_for("RU", "KZ")
    assert config["rules"][0] == "IN-USER,ru,RU-BEST"
    assert config["rules"][-1] == "MATCH,REJECT"
    assert "IN-USER,kz,KZ-BEST" in config["rules"]
    assert [listener["port"] for listener in config["listeners"]] == [7890]
    assert [listener["name"] for listener in config["listeners"]] == ["in-proxia"]
    assert [user["username"] for user in config["listeners"][0]["users"]] == [
        "ru",
        "ru-residential",
        "ru-mobile",
        "ru-consumer",
        "ru-datacenter",
        "ru-http",
        "ru-socks5",
        "kz",
        "kz-residential",
        "kz-mobile",
        "kz-consumer",
        "kz-datacenter",
        "kz-http",
        "kz-socks5",
    ]
    kz_provider = config["proxy-providers"]["proxia-KZ-best"]
    assert parse_qs(urlsplit(kz_provider["url"]).query) == {"country": ["KZ"], "profile": ["best"]}


def test_write_gateway_config_creates_parent_dirs_and_replaces_file(tmp_path: Path) -> None:
    config_path = tmp_path / "gateway" / "config.yaml"
    api = ApiSettings(port=9080, token=TEST_API_TOKEN)
    gateway = gateway_settings(base_port=8800, config_path=config_path)
    settings = UpdaterSettings(countries=("RU", "KZ"), api=api, gateway=gateway)

    written = write_gateway_config(settings)

    assert written == config_path
    assert config_path.stat().st_mode & 0o777 == 0o600
    loaded = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert loaded == build_gateway_config(("RU", "KZ"), gateway=gateway, api=api)
    assert [listener["port"] for listener in loaded["listeners"]] == [8800]
    assert url_netloc(loaded["proxy-providers"]["proxia-RU-best"]["url"]) == "proxia:9080"
    assert not list(config_path.parent.glob("*.tmp"))


def test_compose_mounts_generated_gateway_config_and_limits_host_ports_to_loopback() -> None:
    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    proxia = compose["services"]["proxia"]
    mihomo = compose["services"]["mihomo"]

    assert "proxia-gateway-config:/var/cache/proxia/gateway" in proxia["volumes"]
    assert mihomo["depends_on"]["proxia"]["condition"] == "service_started"
    assert "proxia-access" in mihomo["networks"]
    assert mihomo["command"] == ["-d", "/root/.config/mihomo", "-f", "/etc/proxia/config.yaml"]
    assert "proxia-gateway-config:/etc/proxia:ro" in mihomo["volumes"]
    assert "proxia-mihomo-cache:/root/.config/mihomo/proxies" in mihomo["volumes"]
    assert mihomo["ports"] == [
        "${PROXIA_GATEWAY_BIND:-127.0.0.1}:${PROXIA_GATEWAY_PORT:-7890}:7890",
    ]
    assert "proxia-gateway-config" in compose["volumes"]


def test_gateway_config_supports_route_strategies_and_ipv6() -> None:
    gateway = gateway_settings(
        strategy=GatewayStrategy.URL_TEST,
        route_strategies={"http": GatewayStrategy.FALLBACK},
        tolerance_ms=75,
        ipv6=True,
    )
    config = config_for("RU", gateway=gateway)
    groups = {group["name"]: group for group in config["proxy-groups"]}

    assert config["ipv6"] is True
    assert groups["RU-BEST"]["type"] == "url-test"
    assert groups["RU-BEST"]["tolerance"] == 75
    assert groups["RU-RESIDENTIAL"]["type"] == "url-test"
    assert groups["RU-HTTP"]["type"] == "fallback"
    assert "tolerance" not in groups["RU-HTTP"]
    assert groups["RU-SOCKS5"]["type"] == "url-test"


def test_gateway_config_supports_load_balance_and_controller_secret() -> None:
    gateway = gateway_settings(
        strategy=GatewayStrategy.CONSISTENT_HASHING,
        route_strategies={
            "residential": GatewayStrategy.STICKY_SESSIONS,
            "mobile": GatewayStrategy.ROUND_ROBIN,
            "http": GatewayStrategy.LOAD_BALANCE,
        },
        controller_secret="ctrl-secret",
    )
    config = config_for("RU", gateway=gateway)
    groups = {group["name"]: group for group in config["proxy-groups"]}

    assert config["secret"] == "ctrl-secret"
    assert "external-ui" not in config
    assert "external-ui-url" not in config
    assert groups["RU-BEST"]["type"] == "load-balance"
    assert groups["RU-BEST"]["strategy"] == "consistent-hashing"
    assert groups["RU-RESIDENTIAL"]["type"] == "load-balance"
    assert groups["RU-RESIDENTIAL"]["strategy"] == "sticky-sessions"
    assert groups["RU-MOBILE"]["type"] == "load-balance"
    assert groups["RU-MOBILE"]["strategy"] == "round-robin"
    assert groups["RU-HTTP"]["type"] == "load-balance"
    assert groups["RU-HTTP"]["strategy"] == "round-robin"


@pytest.mark.parametrize(
    ("gateway", "api", "message"),
    [
        (GatewaySettings(password=""), ApiSettings(token="token"), "Gateway password is required"),
        (GatewaySettings(password="bad password"), ApiSettings(token="token"), "must not contain whitespace"),
        (GatewaySettings(password="secret"), ApiSettings(token="bad token"), "must not contain whitespace"),
        (GatewaySettings(password="secret"), ApiSettings(token=""), "API bearer token"),
        (
            GatewaySettings(password="secret", health_interval_s=5.0, health_timeout_ms=5000),
            ApiSettings(token="token"),
            "must be less than health_interval_s",
        ),
        (GatewaySettings(password="secret", tolerance_ms=-1), ApiSettings(token="token"), "tolerance_ms"),
    ],
)
def test_gateway_config_requires_secrets_and_consistent_timers(
    gateway: GatewaySettings,
    api: ApiSettings,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        build_gateway_config(("RU",), gateway=gateway, api=api)
