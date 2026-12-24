"""Mihomo gateway YAML schema."""

from dataclasses import dataclass
from typing import Any

from adaptix import NameStyle, Retort, name_mapping


@dataclass(frozen=True, slots=True)
class GatewayHealthCheckConfig:
    enable: bool
    url: str
    expected_status: int
    interval: int
    timeout: int
    lazy: bool


@dataclass(frozen=True, slots=True)
class GatewayProviderConfig:
    type: str
    url: str
    header: dict[str, list[str]]
    path: str
    interval: int
    health_check: GatewayHealthCheckConfig
    proxy: str | None = None


@dataclass(frozen=True, slots=True)
class GatewayGroupConfig:
    name: str
    type: str
    use: list[str] | None = None
    proxies: list[str] | None = None
    url: str | None = None
    expected_status: int | None = None
    interval: int | None = None
    timeout: int | None = None
    max_failed_times: int | None = None
    lazy: bool | None = None
    empty_fallback: str | None = None
    strategy: str | None = None
    tolerance: int | None = None
    filter_: str | None = None


@dataclass(frozen=True, slots=True)
class GatewayUserConfig:
    username: str
    password: str


@dataclass(frozen=True, slots=True)
class GatewayListenerConfig:
    name: str
    type: str
    port: int
    listen: str
    users: list[GatewayUserConfig]


@dataclass(frozen=True, slots=True)
class GatewayProfileConfig:
    store_selected: bool
    store_fake_ip: bool


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    allow_lan: bool
    bind_address: str
    mode: str
    log_level: str
    ipv6: bool
    unified_delay: bool
    tcp_concurrent: bool
    find_process_mode: str
    external_controller: str
    profile: GatewayProfileConfig
    proxy_providers: dict[str, GatewayProviderConfig]
    proxy_groups: list[GatewayGroupConfig]
    listeners: list[GatewayListenerConfig]
    rules: list[str]
    secret: str | None = None


@dataclass(frozen=True, slots=True)
class ClashSubscriptionConfig:
    mixed_port: int
    allow_lan: bool
    mode: str
    log_level: str
    unified_delay: bool
    tcp_concurrent: bool
    proxy_providers: dict[str, GatewayProviderConfig]
    proxy_groups: list[GatewayGroupConfig]
    rules: list[str]


GATEWAY_RETORT = Retort(
    recipe=[
        name_mapping(name_style=NameStyle.LOWER_KEBAB, trim_trailing_underscore=True),
        name_mapping(GatewayProviderConfig, omit_default=True),
        name_mapping(GatewayGroupConfig, omit_default=True),
        name_mapping(GatewayConfig, omit_default=True),
    ],
)


def dump_gateway_config(config: GatewayConfig | ClashSubscriptionConfig) -> dict[str, Any]:
    dumped: dict[str, Any] = GATEWAY_RETORT.dump(config)
    return dumped
