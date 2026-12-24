from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from proxia.models import AnonymityLevel, Profile, ProxyProtocol, ValidatedProxy, build_proxy_url
from proxia.pool import normalize_domain

NO_STORE_HEADERS = {"Cache-Control": "no-store"}


class CountryProfileQuery(BaseModel):
    """Shared country, profile, and protocol params."""

    model_config = ConfigDict(frozen=True)

    country: Annotated[
        str | None,
        BeforeValidator(lambda v: v.strip().upper() or None if isinstance(v, str) else v),
    ] = Field(
        default=None,
        description="ISO-2 country code (default: first allowed).",
    )
    profile: Profile = Field(
        default=Profile.BEST,
        description="Pool profile.",
    )
    protocol: ProxyProtocol | None = Field(
        default=None,
        description="Proxy protocol (any if omitted).",
    )
    anonymity: AnonymityLevel | None = Field(
        default=None,
        description="Anonymity level (any if omitted).",
    )


class ProxyQuery(CountryProfileQuery):
    exclude: str = Field(
        default="",
        description="Comma-separated host:port exclusions.",
    )
    session: Annotated[
        str | None,
        BeforeValidator(lambda v: v.strip() or None if isinstance(v, str) else v),
    ] = Field(
        default=None,
        description="Sticky session ID.",
    )
    domain: Annotated[
        str | None,
        BeforeValidator(lambda v: normalize_domain(v) or None if isinstance(v, str) else v),
    ] = Field(
        default=None,
        description="Target domain for affinity.",
    )

    @property
    def excluded_set(self) -> set[str]:
        return {part.strip() for part in self.exclude.split(",") if part.strip()}


class ProviderQuery(CountryProfileQuery):
    pass


class ProxyResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    proxy: str
    protocol: ProxyProtocol
    host: str
    port: int
    username: str
    password: str
    country: str
    profile: Profile
    latency_ms: float
    exit_ip: str
    asn: str
    isp: str
    hosting: bool
    mobile: bool
    anonymity: AnonymityLevel = AnonymityLevel.UNKNOWN
    source: str

    @classmethod
    def from_entry(cls, entry: ValidatedProxy, *, country: str, profile: Profile) -> Self:
        proxy = entry.proxy
        return cls(
            proxy=build_proxy_url(proxy),
            protocol=proxy.protocol,
            host=proxy.host,
            port=proxy.port,
            username=proxy.username,
            password=proxy.password,
            country=country,
            profile=profile,
            latency_ms=entry.latency_ms,
            exit_ip=entry.exit_ip,
            asn=entry.geo.asn,
            isp=entry.geo.isp,
            hosting=entry.geo.hosting,
            mobile=entry.geo.mobile,
            anonymity=entry.anonymity,
            source=entry.source,
        )


class FeedbackOutcome(StrEnum):
    OK = "ok"
    BLOCKED = "blocked"
    TIMEOUT = "timeout"
    ERROR = "error"
    CAPTCHA = "captcha"


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    domain: Annotated[
        str,
        BeforeValidator(lambda v: normalize_domain(v) if isinstance(v, str) else v),
    ] = Field(min_length=1, description="Target domain.")
    outcome: FeedbackOutcome = Field(description="Request outcome.")
    proxy: str | None = Field(
        default=None,
        description="Proxy URL, host:port, or mihomo name.",
    )
    status_code: int | None = Field(
        default=None,
        ge=100,
        le=599,
        description="Observed HTTP status.",
    )


class FeedbackResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["recorded"] = "recorded"
    domain: str
    outcome: FeedbackOutcome
    matched_proxies: list[str]
    closed_connections: int = 0
    updated_providers: list[str] = Field(default_factory=list)


class HealthResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "empty"]
    live: int


class ErrorResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    error: str
    country: str | None = None
    countries: list[str] | None = None
    profile: str | None = None
    protocol: str | None = None
    anonymity: str | None = None
    exclude: list[str] | None = None


class ApiError(Exception):
    def __init__(self, status_code: int, *, headers: Mapping[str, str] | None = None, **payload: object) -> None:
        self.status_code = status_code
        self.headers = headers
        self.payload = ErrorResponse.model_validate(payload)
        super().__init__(self.payload.error)
