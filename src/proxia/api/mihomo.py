from collections.abc import Sequence
from typing import Any

import yaml
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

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
