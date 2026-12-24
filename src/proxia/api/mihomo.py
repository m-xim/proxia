from collections.abc import Sequence
from typing import Any

import yaml
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from proxia.gateway.config import ROUTE_DEFINITIONS
from proxia.gateway.schema import (
    ClashSubscriptionConfig,
    GatewayGroupConfig,
    GatewayHealthCheckConfig,
    GatewayProviderConfig,
    dump_gateway_config,
)
from proxia.models import Profile, ProxyProtocol, ValidatedProxy


class MihomoProxy(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    type: ProxyProtocol
    server: str
    port: int
    username: str | None = None
    password: str | None = None


class MihomoProvider(BaseModel):
    model_config = ConfigDict(frozen=True)

    proxies: list[MihomoProxy]


class YamlResponse(JSONResponse):
    media_type = "application/yaml"

    def render(self, content: Any) -> bytes:
        return yaml.safe_dump(content, sort_keys=False, allow_unicode=True).encode("utf-8")


def build_mihomo_provider(entries: Sequence[ValidatedProxy], *, country: str, profile: Profile) -> MihomoProvider:
    seen_names: dict[str, int] = {}
    proxies: list[MihomoProxy] = []
    for entry in entries:
        proxy = entry.proxy
        base_name = f"proxia-{country}-{profile.value}-{proxy.protocol.value}-{proxy.host}-{proxy.port}"
        occurrence = seen_names[base_name] = seen_names.get(base_name, 0) + 1
        name = base_name if occurrence == 1 else f"{base_name}-{occurrence}"
        proxies.append(
            MihomoProxy(
                name=name,
                type=proxy.protocol,
                server=proxy.host,
                port=proxy.port,
                username=proxy.username or None,
                password=proxy.password or None,
            )
        )
    return MihomoProvider(proxies=proxies)


def build_clash_subscription(
    *,
    base_url: str,
    host: str,
    token: str,
    country: str,
    health_url: str = "https://cp.cloudflare.com/generate_204",
) -> dict[str, Any]:
    providers: dict[str, GatewayProviderConfig] = {}
    groups: list[GatewayGroupConfig] = []
    group_names: list[str] = []
    health_check = GatewayHealthCheckConfig(
        enable=True,
        url=health_url,
        expected_status=204,
        interval=20,
        timeout=5000,
        lazy=False,
    )

    for suffix, profile, protocol in ROUTE_DEFINITIONS:
        provider_name = f"proxia-{country.lower()}-{suffix}"
        group_name = f"{country.upper()}-{suffix.upper() if suffix in {'http', 'socks5'} else suffix.capitalize()}"
        query = f"country={country.upper()}&profile={profile.value}"
        if protocol is not None:
            query += f"&protocol={protocol.value}"

        providers[provider_name] = GatewayProviderConfig(
            type="http",
            url=f"{base_url.rstrip('/')}/v1/mihomo.yaml?{query}",
            header={"Authorization": [f"Bearer {token}"]},
            path=f"./proxies/{provider_name}.yaml",
            interval=60,
            health_check=health_check,
        )
        group_names.append(group_name)
        groups.append(
            GatewayGroupConfig(
                name=group_name,
                type="fallback",
                use=[provider_name],
                url=health_url,
                expected_status=204,
                interval=20,
                timeout=5000,
                max_failed_times=1,
                lazy=False,
                empty_fallback="REJECT",
            )
        )

    selector = GatewayGroupConfig(name="Proxia", type="select", proxies=[*group_names, "DIRECT"])
    return dump_gateway_config(
        ClashSubscriptionConfig(
            mixed_port=7890,
            allow_lan=False,
            mode="rule",
            log_level="info",
            unified_delay=True,
            tcp_concurrent=True,
            proxy_providers=providers,
            proxy_groups=[selector, *groups],
            rules=[f"DOMAIN,{host},DIRECT", "MATCH,Proxia"],
        )
    )
