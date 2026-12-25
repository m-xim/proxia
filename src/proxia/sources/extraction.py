from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache

import orjson
from adaptix import ExtraSkip, P, Retort, loader, name_mapping, validator
from adaptix.load_error import LoadError

from proxia.models import ProxyProtocol

HOST_PORT_RE = re.compile(
    r"(?:(?P<scheme>https?|socks(?:4|5h?)?)://)?(?P<host>(?:\d{1,3}\.){3}\d{1,3}):(?P<port>\d{1,5})\b",
    re.IGNORECASE,
)

PROTOCOL_ALIASES: dict[str, ProxyProtocol] = {
    "http": ProxyProtocol.HTTP,
    "https": ProxyProtocol.HTTP,
    "socks": ProxyProtocol.SOCKS5,
    "socks5": ProxyProtocol.SOCKS5,
    "socks5h": ProxyProtocol.SOCKS5,
}


@lru_cache(maxsize=65536)
def is_global_ipv4(value: str) -> bool:
    try:
        return ipaddress.IPv4Address(value.strip()).is_global
    except ValueError:
        return False


def normalize_raw_protocols(raw: object) -> tuple[str, ...]:
    if isinstance(raw, str):
        return (raw,)
    if isinstance(raw, Iterable) and not isinstance(raw, (bytes, bytearray, Mapping)):
        return tuple(item for item in raw if isinstance(item, str))
    return ()


@dataclass(slots=True)
class StructuredProxyItem:
    host: str
    port: int
    protocols: tuple[str, ...] = ()


STRUCTURED_RETORT = Retort(
    recipe=[
        name_mapping(StructuredProxyItem, extra_in=ExtraSkip()),
        loader(P[StructuredProxyItem].port, int),
        loader(P[StructuredProxyItem].protocols, normalize_raw_protocols),
        validator(P[StructuredProxyItem].port, lambda port: 1 <= port <= 65535, "port out of range"),
        validator(P[StructuredProxyItem].host, is_global_ipv4, "non-global IPv4"),
    ]
)


def validate_ipv4_port(host: object, port: object) -> str | None:
    if not isinstance(host, str) or isinstance(port, bool) or not isinstance(port, (int, str)):
        return None
    try:
        port_num = int(port)
    except ValueError:
        return None
    clean_host = host.strip()
    if not (1 <= port_num <= 65535 and is_global_ipv4(clean_host)):
        return None
    return f"{clean_host}:{port_num}"


def extract_records(payload: object) -> list[object]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, Mapping):
        for key in ("data", "rows", "items", "results"):
            if isinstance(records := payload.get(key), list):
                return records
    return []


def extract_structured_json_proxies(text: str, *, default_protocol: ProxyProtocol) -> list[tuple[ProxyProtocol, str]]:
    stripped = text.lstrip()
    if not stripped.startswith(("{", "[")):
        return []
    try:
        payload = orjson.loads(stripped)
    except orjson.JSONDecodeError:
        return []

    records = extract_records(payload)
    if not records:
        return []

    results: list[tuple[ProxyProtocol, str]] = []
    for raw_item in records:
        if not isinstance(raw_item, Mapping):
            continue
        normalized = {
            "host": raw_item.get("ip") or raw_item.get("host") or raw_item.get("ip_address"),
            "port": raw_item.get("port"),
            "protocols": raw_item.get("protocols") or raw_item.get("protocol") or raw_item.get("proto") or (),
        }
        try:
            item = STRUCTURED_RETORT.load(normalized, StructuredProxyItem)
        except LoadError, TypeError, ValueError:
            continue
        hp = f"{item.host.strip()}:{item.port}"
        protos = (
            list(dict.fromkeys(p for r in item.protocols if (p := PROTOCOL_ALIASES.get(r.strip().lower())) is not None))
            if item.protocols
            else [default_protocol]
        )
        results.extend((proto, hp) for proto in protos)
    return results


def extract_global_proxies(text: str, *, default_protocol: ProxyProtocol) -> list[tuple[ProxyProtocol, str]]:
    if structured := extract_structured_json_proxies(text, default_protocol=default_protocol):
        return structured

    results: list[tuple[ProxyProtocol, str]] = []
    for match in HOST_PORT_RE.finditer(text):
        if (hp := validate_ipv4_port(match.group("host"), match.group("port"))) is None:
            continue
        if raw_scheme := (match.group("scheme") or "").lower():
            if (proto := PROTOCOL_ALIASES.get(raw_scheme)) is None:
                continue
        else:
            proto = default_protocol
        results.append((proto, hp))
    return results
