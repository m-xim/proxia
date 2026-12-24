"""Parse checker JSON records."""

import ipaddress
from collections.abc import Iterable, Mapping
from typing import Annotated

import structlog
from pydantic import BaseModel, BeforeValidator, Field, ValidationError
from structlog.typing import FilteringBoundLogger

from proxia.classification.heuristics import classify_hosting, classify_mobile
from proxia.models import DEFAULT_COUNTRIES, GeoInfo, ProxyAddress, ProxyProtocol, ValidatedProxy

logger: FilteringBoundLogger = structlog.get_logger()


def normalize_countries(countries: Iterable[str]) -> frozenset[str]:
    allowed = frozenset(country.strip().upper() for country in countries if country and country.strip())
    return allowed or frozenset(DEFAULT_COUNTRIES)


def strip_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def global_ip(value: object) -> str:
    addr = ipaddress.ip_address(strip_text(value))
    if not addr.is_global:
        raise ValueError("IP address is not global")
    return str(addr)


CleanStr = Annotated[str, BeforeValidator(strip_text)]
GlobalIP = Annotated[str, BeforeValidator(global_ip)]


class _ScrapedCountry(BaseModel):
    iso_code: Annotated[str, BeforeValidator(lambda v: strip_text(v).upper())]


class _ScrapedGeolocation(BaseModel):
    country: _ScrapedCountry


class _ScrapedAsn(BaseModel):
    autonomous_system_number: Annotated[
        int | None,
        BeforeValidator(lambda v: None if isinstance(v, bool) or v is None else v),
    ] = None
    autonomous_system_organization: CleanStr = ""


class _ScrapedProxy(BaseModel):
    protocol: Annotated[ProxyProtocol, BeforeValidator(lambda v: strip_text(v).lower())]
    host: GlobalIP
    port: int = Field(ge=1, le=65535)
    timeout: float = Field(ge=0)
    exit_ip: GlobalIP
    geolocation: _ScrapedGeolocation
    username: CleanStr = ""
    password: CleanStr = ""
    asn: Annotated[_ScrapedAsn, BeforeValidator(lambda v: v if isinstance(v, dict) else {})] = Field(
        default_factory=_ScrapedAsn
    )

    def to_validated(self, *, source: str) -> ValidatedProxy:
        organization = self.asn.autonomous_system_organization
        asn_number = self.asn.autonomous_system_number
        return ValidatedProxy(
            proxy=ProxyAddress(
                protocol=self.protocol,
                host=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
            ),
            source=source,
            exit_ip=self.exit_ip,
            latency_ms=round(self.timeout * 1000, 2),
            geo=GeoInfo(
                country_code=self.geolocation.country.iso_code,
                isp=organization,
                org=organization,
                asn=f"AS{asn_number}" if asn_number is not None else "",
                hosting=classify_hosting(organization),
                mobile=classify_mobile(organization),
            ),
        )


def _extract_country_code(item: Mapping[str, object]) -> str | None:
    geo = item.get("geolocation")
    if not isinstance(geo, Mapping):
        return None
    country = geo.get("country")
    if not isinstance(country, Mapping):
        return None
    raw_code = country.get("iso_code")
    return raw_code.strip().upper() if isinstance(raw_code, str) else None


def parse_proxy_payload(
    payload: object,
    *,
    countries: Iterable[str] = DEFAULT_COUNTRIES,
    source: str,
) -> list[ValidatedProxy]:
    if not isinstance(payload, list):
        logger.warning("Proxy payload is not a list", source=source)
        return []

    allowed = normalize_countries(countries)
    best_by_proxy: dict[ProxyAddress, ValidatedProxy] = {}
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        # Pre-filter by country before full Pydantic validation.
        if _extract_country_code(item) not in allowed:
            continue
        try:
            scraped = _ScrapedProxy.model_validate(item)
        except ValidationError:
            continue
        validated = scraped.to_validated(source=source)
        existing = best_by_proxy.get(validated.proxy)
        if existing is None or validated.latency_ms < existing.latency_ms:
            best_by_proxy[validated.proxy] = validated

    return sorted(best_by_proxy.values(), key=lambda item: (item.latency_ms, str(item.proxy)))
