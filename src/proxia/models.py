from dataclasses import dataclass
from enum import StrEnum

from yarl import URL

DEFAULT_COUNTRIES: tuple[str, ...] = ("RU",)
MAX_UPSTREAMS_PER_PROFILE = 64


class ProxyProtocol(StrEnum):
    HTTP = "http"
    SOCKS5 = "socks5"


class Profile(StrEnum):
    BEST = "best"
    RESIDENTIAL = "residential"
    MOBILE = "mobile"
    CONSUMER = "consumer"
    DATACENTER = "datacenter"


class GatewayStrategy(StrEnum):
    FALLBACK = "fallback"
    URL_TEST = "url-test"
    LOAD_BALANCE = "load-balance"
    ROUND_ROBIN = "round-robin"
    CONSISTENT_HASHING = "consistent-hashing"
    STICKY_SESSIONS = "sticky-sessions"


class AnonymityLevel(StrEnum):
    UNKNOWN = "unknown"
    ELITE = "elite"
    ANONYMOUS = "anonymous"
    TRANSPARENT = "transparent"


@dataclass(frozen=True, slots=True)
class ProxyAddress:
    protocol: ProxyProtocol
    host: str
    port: int
    username: str = ""
    password: str = ""

    @property
    def host_port(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def key(self) -> str:
        """Unique proxy key."""
        base = f"{self.protocol.value}://{self.host}:{self.port}"
        return f"{self.username}@{base}" if self.username else base

    def __str__(self) -> str:
        return self.key


@dataclass(frozen=True, slots=True)
class GeoInfo:
    country_code: str
    isp: str = ""
    org: str = ""
    asn: str = ""
    hosting: bool = False
    mobile: bool = False


@dataclass(frozen=True, slots=True)
class ValidatedProxy:
    proxy: ProxyAddress
    source: str
    exit_ip: str
    latency_ms: float
    geo: GeoInfo
    anonymity: AnonymityLevel = AnonymityLevel.UNKNOWN

    def rank_key(self) -> tuple[bool, float, str]:
        return self.geo.hosting, self.latency_ms, str(self.proxy)


def build_proxy_url(proxy: ProxyAddress) -> str:
    return str(
        URL.build(
            scheme=proxy.protocol.value,
            user=proxy.username or None,
            password=proxy.password or None,
            host=proxy.host,
            port=proxy.port,
        )
    )
