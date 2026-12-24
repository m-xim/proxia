import ipaddress
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import zapros

from proxia.models import AnonymityLevel, ProxyAddress, ValidatedProxy
from proxia.pool import ProxyPool

CHECK_TIMEOUT_CAP_S = 5.0
MIN_CHECK_TIMEOUT_S = 0.5

IP_LEAK_HEADERS = frozenset(
    {
        "x-forwarded-for",
        "x-real-ip",
        "client-ip",
        "forwarded",
        "cf-connecting-ip",
        "true-client-ip",
        "x-client-ip",
        "x-cluster-client-ip",
    }
)
PROXY_REVEAL_HEADERS = frozenset(
    {
        "via",
        "proxy-connection",
        "x-proxy-id",
        "forwarded-for",
    }
)
INJECTION_RE = re.compile(r"<\s*(?:script|html|iframe|!doctype)\b", re.IGNORECASE)


class ProxyValidator(Protocol):
    async def __call__(self, entry: ValidatedProxy, /) -> bool: ...


@dataclass(frozen=True, slots=True)
class ZaprosProxyURL:
    """Raw credentials URL for zapros (skips percent-decoding)."""

    protocol: str
    hostname: str
    port: str
    username: str
    password: str


def proxy_context(proxy: ProxyAddress, *, timeout_s: float) -> dict[str, Any]:
    proxy_url = ZaprosProxyURL(
        protocol=f"{proxy.protocol.value}:",
        hostname=proxy.host,
        port=str(proxy.port),
        username=proxy.username,
        password=proxy.password,
    )
    return {
        "timeouts": {"total": timeout_s},
        "network": {"proxy": {"url": proxy_url}},
    }


def classify_anonymity(headers: Mapping[str, str], *, client_ip: str = "") -> AnonymityLevel:
    normalized = {k.strip().lower(): v.strip() for k, v in headers.items() if k.strip()}
    leaked_ip = client_ip.strip()
    if leaked_ip:
        for header_name in IP_LEAK_HEADERS:
            if header_name in normalized and leaked_ip in normalized[header_name]:
                return AnonymityLevel.TRANSPARENT
    if any(header_name in normalized for header_name in IP_LEAK_HEADERS | PROXY_REVEAL_HEADERS):
        return AnonymityLevel.ANONYMOUS
    return AnonymityLevel.ELITE


def has_content_injection(body: str) -> bool:
    return bool(INJECTION_RE.search(body))


def with_nonce(url: str, nonce: str) -> str:
    parsed = zapros.URL(url)
    parsed.search_params.set("nonce", nonce)
    return str(parsed)


class CheckUrlValidator:
    """Verify proxy via HTTPS exit-IP check."""

    def __init__(
        self,
        *,
        url: str,
        timeout_s: float,
        client: zapros.AsyncClient | None = None,
    ) -> None:
        self.url = url
        self.timeout_s = min(max(timeout_s, MIN_CHECK_TIMEOUT_S), CHECK_TIMEOUT_CAP_S)
        self._client = client

    async def _check(self, client: zapros.AsyncClient, context: Any, expected_ip: str) -> bool:
        response = await client.get(self.url, context=context)
        await response.aread()
        if response.status != 200:
            return False
        if has_content_injection(response.text):
            return False
        fetched_ip = str(ipaddress.ip_address(response.text.strip()))
        return fetched_ip == expected_ip

    async def __call__(self, entry: ValidatedProxy) -> bool:
        context: Any = proxy_context(entry.proxy, timeout_s=self.timeout_s)
        try:
            if self._client is not None:
                return await self._check(self._client, context, entry.exit_ip)
            async with zapros.AsyncClient() as client:
                return await self._check(client, context, entry.exit_ip)
        except OSError, TimeoutError, ValueError, zapros.ZaprosError:
            return False


class JudgeValidator:
    """Verify proxy via HTTPS judge endpoint."""

    def __init__(
        self,
        *,
        url: str,
        timeout_s: float = 5.0,
        client_ip: str = "",
        pool: ProxyPool | None = None,
        client: zapros.AsyncClient | None = None,
        fallback: ProxyValidator | None = None,
    ) -> None:
        self.url = url
        self.timeout_s = max(timeout_s, MIN_CHECK_TIMEOUT_S)
        self.client_ip = client_ip.strip()
        self.pool = pool
        self._client = client
        self._fallback = fallback

    async def _run_fallback(self, entry: ValidatedProxy) -> bool:
        if self._fallback is not None:
            return await self._fallback(entry)
        return False

    async def _check(self, client: zapros.AsyncClient, context: Any, entry: ValidatedProxy) -> bool:
        nonce = secrets.token_hex(8)
        target_url = with_nonce(self.url, nonce)
        response = await client.get(target_url, context=context)
        await response.aread()
        if response.status == 429 or response.status >= 500:
            return await self._run_fallback(entry)
        if response.status != 200:
            return False
        if has_content_injection(response.text):
            return False
        payload = response.json
        if not isinstance(payload, dict):
            return await self._run_fallback(entry)
        args = payload.get("args")
        if isinstance(args, dict) and args.get("nonce") != nonce:
            return False
        origin = payload.get("origin") or payload.get("ip")
        if isinstance(origin, str) and origin.strip():
            first_ip = str(ipaddress.ip_address(origin.split(",")[0].strip()))
            if first_ip != entry.exit_ip:
                return False
        headers = payload.get("headers")
        if not isinstance(headers, dict):
            return await self._run_fallback(entry)
        anonymity = classify_anonymity({str(k): str(v) for k, v in headers.items()}, client_ip=self.client_ip)
        if self.pool is not None:
            self.pool.set_anonymity(entry.proxy, anonymity)
        return True

    async def __call__(self, entry: ValidatedProxy) -> bool:
        context: Any = proxy_context(entry.proxy, timeout_s=self.timeout_s)
        try:
            if self._client is not None:
                return await self._check(self._client, context, entry)
            async with zapros.AsyncClient() as client:
                return await self._check(client, context, entry)
        except OSError, TimeoutError, ValueError, zapros.ZaprosError:
            return await self._run_fallback(entry)
