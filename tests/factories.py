from proxia.models import GeoInfo, ProxyAddress, ProxyProtocol, ValidatedProxy


def make_proxy(host: str = "5.6.7.8", protocol: ProxyProtocol = ProxyProtocol.HTTP, port: int = 8080) -> ProxyAddress:
    return ProxyAddress(protocol, host, port)


def make_validated(
    target: ProxyAddress | str = "5.6.7.8",
    latency: float = 100.0,
    *,
    protocol: ProxyProtocol = ProxyProtocol.HTTP,
    port: int = 8080,
    exit_ip: str | None = None,
    source: str = "test",
    country: str = "RU",
    asn: str = "",
    isp: str = "",
    org: str = "",
    hosting: bool = False,
    mobile: bool = False,
) -> ValidatedProxy:
    proxy = target if isinstance(target, ProxyAddress) else ProxyAddress(protocol, target, port)
    return ValidatedProxy(
        proxy=proxy,
        source=source,
        exit_ip=proxy.host if exit_ip is None else exit_ip,
        latency_ms=latency,
        geo=GeoInfo(
            country_code=country,
            asn=asn,
            isp=isp,
            org=org,
            hosting=hosting,
            mobile=mobile,
        ),
    )


def make_scraped_item(
    host: str = "5.6.7.8",
    *,
    protocol: str = "http",
    port: int = 8080,
    timeout: float = 0.25,
    country: str = "RU",
    asn_org: str = "MTS PJSC Mobile",
    **overrides: object,
) -> dict[str, object]:
    item: dict[str, object] = {
        "protocol": protocol,
        "username": None,
        "password": None,
        "host": host,
        "port": port,
        "timeout": timeout,
        "exit_ip": host,
        "asn": {
            "autonomous_system_number": 12345,
            "autonomous_system_organization": asn_org,
        },
        "geolocation": {"country": {"iso_code": country}, "city": {"names": {"en": "Moscow"}}},
    }
    item.update(overrides)
    return item
