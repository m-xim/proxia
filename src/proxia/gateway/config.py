import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import yaml

from proxia.fs import atomic_write_text
from proxia.gateway.schema import (
    GatewayConfig,
    GatewayGroupConfig,
    GatewayHealthCheckConfig,
    GatewayListenerConfig,
    GatewayProfileConfig,
    GatewayProviderConfig,
    GatewayUserConfig,
    dump_gateway_config,
)
from proxia.models import GatewayStrategy, Profile, ProxyProtocol
from proxia.settings import ApiSettings, GatewaySettings, UpdaterSettings, validate_gateway_settings

GATEWAY_HOME_DIR = "/root/.config/mihomo"
GATEWAY_CONTROLLER = "0.0.0.0:9090"


def resolve_group_strategy(strategy: GatewayStrategy) -> tuple[str, str | None]:
    if strategy is GatewayStrategy.LOAD_BALANCE:
        return "load-balance", GatewayStrategy.ROUND_ROBIN.value
    if strategy in (
        GatewayStrategy.ROUND_ROBIN,
        GatewayStrategy.CONSISTENT_HASHING,
        GatewayStrategy.STICKY_SESSIONS,
    ):
        return "load-balance", strategy.value
    return strategy.value, None


ROUTE_DEFINITIONS: tuple[tuple[str, Profile, ProxyProtocol | None], ...] = (
    ("best", Profile.BEST, None),
    ("residential", Profile.RESIDENTIAL, None),
    ("mobile", Profile.MOBILE, None),
    ("consumer", Profile.CONSUMER, None),
    ("datacenter", Profile.DATACENTER, None),
    ("http", Profile.BEST, ProxyProtocol.HTTP),
    ("socks5", Profile.BEST, ProxyProtocol.SOCKS5),
)
ROUTES_PER_COUNTRY = len(ROUTE_DEFINITIONS)


@dataclass(frozen=True, slots=True)
class GatewayRoute:
    country: str
    label: str
    profile: Profile
    protocol: ProxyProtocol | None
    port: int
    provider: str
    group: str
    api_port: int = 8080

    @property
    def provider_url(self) -> str:
        query = {"country": self.country, "profile": self.profile.value}
        return f"http://proxia:{self.api_port}/v1/mihomo.yaml?{urlencode(query)}"

    @property
    def provider_filter(self) -> str | None:
        if self.protocol is None:
            return None
        return f"^proxia-{re.escape(self.country)}-{self.profile.value}-{self.protocol.value}-"

    @property
    def cache_path(self) -> str:
        return f"{GATEWAY_HOME_DIR}/proxies/{self.provider}.yaml"

    @property
    def username(self) -> str:
        """Route username (``ru`` or ``ru-<label>``)."""
        country = self.country.lower()
        return country if self.label == "best" else f"{country}-{self.label}"

    @property
    def listener(self) -> str:
        return "in-proxia"


def gateway_routes(
    countries: tuple[str, ...],
    *,
    base_port: int = 7890,
    api_port: int = 8080,
) -> tuple[GatewayRoute, ...]:
    """Build route definitions per country."""
    routes: list[GatewayRoute] = []
    for raw_country in countries:
        country = raw_country.strip().upper()
        for label, profile, protocol in ROUTE_DEFINITIONS:
            routes.append(
                GatewayRoute(
                    country=country,
                    label=label,
                    profile=profile,
                    protocol=protocol,
                    port=base_port,
                    # Shared provider per profile; protocol routes filter by prefix.
                    provider=f"proxia-{country}-{profile.value}",
                    group=f"{country}-{label.upper()}",
                    api_port=api_port,
                )
            )
    if not routes:
        msg = "At least one country is required for the gateway"
        raise ValueError(msg)
    return tuple(routes)


def build_gateway_config(
    countries: tuple[str, ...],
    *,
    gateway: GatewaySettings | None = None,
    api: ApiSettings | None = None,
) -> dict[str, Any]:
    gw = gateway or GatewaySettings()
    effective_api = api or ApiSettings()
    validate_gateway_settings(gw, effective_api)
    routes = gateway_routes(countries, base_port=gw.base_port, api_port=effective_api.port)

    interval_s = max(1, round(gw.health_interval_s))

    proxy_providers = {
        route.provider: GatewayProviderConfig(
            type="http",
            url=route.provider_url,
            header={"Authorization": [f"Bearer {effective_api.token}"]},
            # Bypass proxy groups when fetching provider.
            proxy="DIRECT",
            path=route.cache_path,
            interval=60,
            health_check=GatewayHealthCheckConfig(
                enable=True,
                url=gw.health_url,
                expected_status=204,
                interval=interval_s,
                timeout=gw.health_timeout_ms,
                lazy=gw.health_lazy,
            ),
        )
        for route in routes
        if route.protocol is None
    }

    proxy_groups = [
        GatewayGroupConfig(
            name=route.group,
            type=(group_type := resolve_group_strategy(strategy := gw.strategy_for(route.label)))[0],
            strategy=group_type[1],
            use=[route.provider],
            url=gw.health_url,
            expected_status=204,
            interval=interval_s,
            timeout=gw.health_timeout_ms,
            max_failed_times=gw.max_failed_times,
            lazy=gw.health_lazy,
            # Reject traffic instead of leaking DIRECT when provider is empty.
            empty_fallback="REJECT",
            tolerance=gw.tolerance_ms if strategy is GatewayStrategy.URL_TEST else None,
            filter_=route.provider_filter,
        )
        for route in routes
    ]

    listeners = [
        GatewayListenerConfig(
            name="in-proxia",
            type="mixed",
            port=gw.base_port,
            listen="0.0.0.0",  # noqa: S104 - docker-network / loopback only
            # Username selects route via IN-USER.
            users=[GatewayUserConfig(username=route.username, password=gw.password) for route in routes],
        )
    ]

    gateway_config = GatewayConfig(
        allow_lan=True,
        bind_address="*",
        mode="rule",
        log_level="warning",
        ipv6=gw.ipv6,
        unified_delay=True,
        tcp_concurrent=True,
        find_process_mode="off",
        external_controller=gw.controller_listen.strip() or GATEWAY_CONTROLLER,
        secret=gw.controller_secret or None,
        profile=GatewayProfileConfig(store_selected=False, store_fake_ip=False),
        proxy_providers=proxy_providers,
        proxy_groups=proxy_groups,
        listeners=listeners,
        rules=[
            *(f"IN-USER,{route.username},{route.group}" for route in routes),
            "MATCH,REJECT",
        ],
    )
    return dump_gateway_config(gateway_config)


def write_gateway_config(settings: UpdaterSettings) -> Path:
    config = build_gateway_config(
        settings.countries,
        gateway=settings.gateway,
        api=settings.api,
    )
    path = settings.gateway.config_path
    # Mode 0600: contains secrets.
    atomic_write_text(path, yaml.safe_dump(config, sort_keys=False, allow_unicode=True), mode=0o600)
    return path
