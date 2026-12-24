import os
from pathlib import Path

import pytest
from dature.errors import DatureConfigError

from proxia.models import GatewayStrategy
from proxia.settings import ApiSettings, load_settings


@pytest.fixture(autouse=True)
def clean_proxia_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [key for key in os.environ if key.startswith("PROXIA_")]:
        monkeypatch.delenv(key, raising=False)


def test_load_settings_defaults() -> None:
    settings = load_settings()

    assert settings.countries == ("RU",)
    assert settings.api == ApiSettings()
    assert settings.api.host == "0.0.0.0"  # noqa: S104
    assert settings.api.port == 8080
    assert settings.api.token == ""
    assert settings.gateway.password == ""
    assert settings.gateway.strategy is GatewayStrategy.FALLBACK
    assert settings.gateway.strategy_for("http") is GatewayStrategy.FALLBACK
    assert settings.gateway.tolerance_ms == 50
    assert settings.gateway.ipv6 is False
    assert settings.status_path == Path("/var/cache/proxia/status.json")
    assert settings.checker.work_dir == Path("/var/cache/proxia/checker")
    assert settings.prechecked.enabled is True
    assert settings.classification.enabled is True


def test_load_settings_reads_dature_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROXIA_COUNTRIES", "RU, kz, RU")
    monkeypatch.setenv("PROXIA_API_HOST", "127.0.0.1")
    monkeypatch.setenv("PROXIA_API_PORT", "18080")
    monkeypatch.setenv("PROXIA_CHECK_TIMEOUT_S", "3.5")
    monkeypatch.setenv("PROXIA_CHECK_CONNECT_TIMEOUT_S", "2.0")
    monkeypatch.setenv("PROXIA_CHECK_CONCURRENCY", "64")
    monkeypatch.setenv("PROXIA_CHECKER_MAX_SOURCES_PER_CYCLE", "15")
    monkeypatch.setenv("PROXIA_CHECKER_EXTRA_HTTP_URLS", "https://example.com/a.txt, ./local.txt")
    monkeypatch.setenv("PROXIA_CHECKER_EXTRA_SOCKS5_URLS", "https://example.com/s5.txt")
    monkeypatch.setenv("PROXIA_DB_PATH", "/var/cache/proxia/custom.db")
    monkeypatch.setenv("PROXIA_PRECHECKED_ENABLED", "false")
    monkeypatch.setenv("PROXIA_CLASSIFICATION_CACHE_TTL_S", "3600")
    monkeypatch.setenv("PROXIA_LOG_JSON", "false")
    monkeypatch.setenv("PROXIA_CHECK_URL", "https://example.com/ip")
    monkeypatch.setenv("PROXIA_API_TOKEN", "api-token")
    monkeypatch.setenv("PROXIA_GATEWAY_PASSWORD", "gw-pass")
    monkeypatch.setenv("PROXIA_GATEWAY_STRATEGY", "url-test")
    monkeypatch.setenv("PROXIA_GATEWAY_STRATEGY_HTTP", "fallback")
    monkeypatch.setenv("PROXIA_GATEWAY_TOLERANCE_MS", "75")
    monkeypatch.setenv("PROXIA_GATEWAY_IPV6", "true")
    monkeypatch.setenv("PROXIA_POOL_SNAPSHOT_MAX_AGE_S", "3600")

    settings = load_settings()

    assert settings.countries == ("RU", "KZ")
    assert settings.api.host == "127.0.0.1"
    assert settings.api.port == 18080
    assert settings.checker.timeout_s == 3.5
    assert settings.checker.connect_timeout_s == 2.0
    assert settings.checker.concurrency == 64
    assert settings.checker.max_sources_per_cycle == 15
    assert settings.checker.extra_http_urls == ("https://example.com/a.txt", "./local.txt")
    assert settings.checker.extra_socks5_urls == ("https://example.com/s5.txt",)
    assert settings.db_path == Path("/var/cache/proxia/custom.db")
    assert settings.checker.check_url == "https://example.com/ip"
    assert settings.prechecked.enabled is False
    assert settings.classification.cache_ttl_s == 3600.0
    assert settings.log_json is False
    assert settings.api.token == "api-token"
    assert settings.gateway.password == "gw-pass"
    assert settings.gateway.strategy is GatewayStrategy.URL_TEST
    assert settings.gateway.strategy_for("best") is GatewayStrategy.URL_TEST
    assert settings.gateway.strategy_for("http") is GatewayStrategy.FALLBACK
    assert settings.gateway.tolerance_ms == 75
    assert settings.gateway.ipv6 is True
    assert settings.pool_snapshot_max_age_s == 3600.0


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"PROXIA_CHECK_TIMEOUT_S": "0"}, "must be greater than 0"),
        ({"PROXIA_API_PORT": "70000"}, "less than or equal to 65535"),
        ({"PROXIA_API_HOST": "  "}, "must not be empty"),
        ({"PROXIA_CHECK_CONCURRENCY": "0"}, "greater than or equal to 1"),
        ({"PROXIA_MAX_UPSTREAMS": "0"}, "greater than or equal to 1"),
        ({"PROXIA_API_TOKEN": "has space"}, "must contain no whitespace"),
        ({"PROXIA_GATEWAY_PASSWORD": "has space"}, "must contain no whitespace"),
        ({"PROXIA_GATEWAY_STRATEGY": "random"}, "must be one of:"),
        ({"PROXIA_GATEWAY_STRATEGY_HTTP": "random"}, "must be empty or one of:"),
        ({"PROXIA_GATEWAY_HEALTH_TIMEOUT_MS": "50"}, "greater than or equal to 100"),
        ({"PROXIA_GATEWAY_TOLERANCE_MS": "-1"}, "greater than or equal to 0"),
    ],
)
def test_load_settings_validates(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], message: str) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(DatureConfigError) as exc_info:
        load_settings()

    details = "\n".join(str(error) for error in exc_info.value.exceptions)
    assert message in details
