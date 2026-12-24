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
    proxy: str
    path: str
    interval: int
    health_check: GatewayHealthCheckConfig


@dataclass(frozen=True, slots=True)
class GatewayGroupConfig:
    name: str
    type: str
    use: list[str]
    url: str
    expected_status: int
    interval: int
    timeout: int
    max_failed_times: int
    lazy: bool
    empty_fallback: str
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


GATEWAY_RETORT = Retort(
    recipe=[
        name_mapping(name_style=NameStyle.LOWER_KEBAB, trim_trailing_underscore=True),
        name_mapping(GatewayGroupConfig, omit_default=True),
        name_mapping(GatewayConfig, omit_default=True),
    ],
)


def dump_gateway_config(config: GatewayConfig) -> dict[str, Any]:
    dumped: dict[str, Any] = GATEWAY_RETORT.dump(config)
    return dumped
