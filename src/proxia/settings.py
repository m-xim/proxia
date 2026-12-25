from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NewType, cast

from dature import EnvSource, F, V, load

from proxia.models import DEFAULT_COUNTRIES, MAX_UPSTREAMS_PER_PROFILE, GatewayStrategy

if TYPE_CHECKING:
    from dature.type_aliases import TypeLoaderMap

Countries = NewType("Countries", tuple[str, ...])
UrlList = NewType("UrlList", tuple[str, ...])

PositiveFloat = Annotated[float, V > 0]
PositiveInt = Annotated[int, V >= 1]
NonNegativeInt = Annotated[int, V >= 0]
PortNumber = Annotated[int, (V >= 1) & (V <= 65535)]
HealthTimeoutMs = Annotated[int, (V >= 100) & (V <= 60000)]
NonBlankStr = Annotated[str, V.check(lambda value: bool(value.strip()), error_message="must not be empty")]
NoWhitespaceStr = Annotated[
    str,
    V.check(
        lambda value: not value or not any(ch.isspace() for ch in value), error_message="must contain no whitespace"
    ),
]

STRATEGY_VALUES = frozenset(strategy.value for strategy in GatewayStrategy)
STRATEGY_LIST = ", ".join(sorted(STRATEGY_VALUES))
StrategyStr = Annotated[
    str,
    V.check(lambda value: value.strip().lower() in STRATEGY_VALUES, error_message=f"must be one of: {STRATEGY_LIST}"),
]
OptionalStrategyStr = Annotated[
    str,
    V.check(
        lambda value: not value.strip() or value.strip().lower() in STRATEGY_VALUES,
        error_message=f"must be empty or one of: {STRATEGY_LIST}",
    ),
]


def parse_countries(raw: str) -> Countries:
    countries = [
        code
        for part in raw.split(",")
        if (code := part.strip().upper()) and len(code) == 2 and code.isascii() and code.isalpha()
    ]
    return Countries(tuple(dict.fromkeys(countries)) or DEFAULT_COUNTRIES)


def parse_url_list(raw: str) -> UrlList:
    urls = [item for part in raw.split(",") if (item := part.strip())]
    return UrlList(tuple(dict.fromkeys(urls)))


@dataclass(frozen=True, slots=True)
class ApiSettings:
    host: NonBlankStr = "0.0.0.0"  # noqa: S104 - bound inside docker network only
    port: PortNumber = 8080
    token: NoWhitespaceStr = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class GatewayRouteStrategies:
    best: OptionalStrategyStr = ""
    residential: OptionalStrategyStr = ""
    mobile: OptionalStrategyStr = ""
    consumer: OptionalStrategyStr = ""
    datacenter: OptionalStrategyStr = ""
    http: OptionalStrategyStr = ""
    socks5: OptionalStrategyStr = ""

    def to_dict(self) -> dict[str, GatewayStrategy]:
        return {
            label: GatewayStrategy(raw.strip().lower())
            for label in ("best", "residential", "mobile", "consumer", "datacenter", "http", "socks5")
            if (raw := getattr(self, label).strip())
        }


@dataclass(frozen=True, slots=True)
class GatewaySettings:
    base_port: PortNumber = 7890
    config_path: Path = Path("/var/cache/proxia/gateway/config.yaml")
    password: NoWhitespaceStr = field(default="", repr=False)
    health_url: NonBlankStr = "https://cp.cloudflare.com/generate_204"
    health_interval_s: PositiveFloat = 60.0
    health_timeout_ms: HealthTimeoutMs = 5000
    health_lazy: bool = False
    max_failed_times: PositiveInt = 2
    strategy: GatewayStrategy = GatewayStrategy.FALLBACK
    route_strategies: dict[str, GatewayStrategy] = field(default_factory=dict)
    tolerance_ms: NonNegativeInt = 50
    ipv6: bool = False
    controller_url: str = "http://mihomo:9090"
    controller_listen: NonBlankStr = "0.0.0.0:9090"
    controller_secret: NoWhitespaceStr = field(default="", repr=False)
    controller_poll_interval_s: PositiveFloat = 15.0

    def strategy_for(self, label: str) -> GatewayStrategy:
        return self.route_strategies.get(label, self.strategy)


@dataclass(frozen=True, slots=True)
class CheckerSettings:
    binary: str = "proxy-scraper-checker"
    work_dir: Path = Path("/var/cache/proxia/checker")
    check_url: str = "https://ipv4.icanhazip.com"
    timeout_s: PositiveFloat = 8.0
    connect_timeout_s: PositiveFloat = 4.0
    concurrency: PositiveInt = 256
    fetch_concurrency: PositiveInt = 12
    run_timeout_s: PositiveFloat = 600.0
    max_proxies_per_source: NonNegativeInt = 100000
    max_candidates_per_protocol: NonNegativeInt = 30000
    max_sources_per_cycle: NonNegativeInt = 50
    extra_http_urls: UrlList = UrlList(())
    extra_socks5_urls: UrlList = UrlList(())


@dataclass(frozen=True, slots=True)
class PrecheckedSettings:
    enabled: bool = True
    url: str = "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies.json"
    timeout_s: PositiveFloat = 30.0


@dataclass(frozen=True, slots=True)
class ClassificationSettings:
    enabled: bool = True
    cache_ttl_s: PositiveFloat = 86400.0


@dataclass(frozen=True, slots=True)
class JudgeSettings:
    enabled: bool = False
    url: str = "https://httpbin.org/get"
    client_ip: str = ""
    timeout_s: PositiveFloat = 5.0


@dataclass(frozen=True, slots=True)
class UpdaterSettings:
    api: ApiSettings = field(default_factory=ApiSettings)
    gateway: GatewaySettings = field(default_factory=GatewaySettings)
    checker: CheckerSettings = field(default_factory=CheckerSettings)
    prechecked: PrecheckedSettings = field(default_factory=PrecheckedSettings)
    classification: ClassificationSettings = field(default_factory=ClassificationSettings)
    judge: JudgeSettings = field(default_factory=JudgeSettings)
    status_path: Path = Path("/var/cache/proxia/status.json")
    status_max_age_s: PositiveFloat = 900.0
    check_interval_s: PositiveFloat = 90.0
    scrape_interval_s: PositiveFloat = 600.0
    retry_interval_s: PositiveFloat = 60.0
    max_upstreams_per_profile: PositiveInt = MAX_UPSTREAMS_PER_PROFILE
    low_pool_threshold: NonNegativeInt = 5
    pool_snapshot_max_age_s: PositiveFloat = 86400.0
    db_path: Path | None = None
    proxy_ttl_s: PositiveFloat = 259200.0
    known_live_max_age_s: PositiveFloat = 172800.0
    countries: tuple[str, ...] = DEFAULT_COUNTRIES
    log_json: bool = True


@dataclass(frozen=True, slots=True)
class _RootEnv:
    countries: Countries = Countries(DEFAULT_COUNTRIES)
    status_path: Path = Path("/var/cache/proxia/status.json")
    status_max_age_s: PositiveFloat = 900.0
    check_interval_s: PositiveFloat = 90.0
    scrape_interval_s: PositiveFloat = 600.0
    retry_interval_s: PositiveFloat = 60.0
    max_upstreams: PositiveInt = MAX_UPSTREAMS_PER_PROFILE
    low_pool_threshold: NonNegativeInt = 5
    pool_snapshot_max_age_s: PositiveFloat = 86400.0
    db_path: Path = Path("/var/cache/proxia/proxia.db")
    proxy_ttl_s: PositiveFloat = 259200.0
    known_live_max_age_s: PositiveFloat = 172800.0
    log_json: bool = True


def parse_gateway_strategy(raw: object) -> GatewayStrategy:
    if isinstance(raw, GatewayStrategy):
        return raw
    if not isinstance(raw, str):
        raise TypeError(f"must be one of: {STRATEGY_LIST}")
    normalized = raw.strip().lower()
    if normalized not in STRATEGY_VALUES:
        raise ValueError(f"must be one of: {STRATEGY_LIST}")
    return GatewayStrategy(normalized)


def load_settings() -> UpdaterSettings:
    api = load(EnvSource(prefix="PROXIA_API_"), schema=ApiSettings)
    api = replace(api, host=api.host.strip())

    route_strategies = load(EnvSource(prefix="PROXIA_GATEWAY_STRATEGY_"), schema=GatewayRouteStrategies).to_dict()
    gateway = load(
        EnvSource(prefix="PROXIA_GATEWAY_"),
        schema=GatewaySettings,
        type_loaders={GatewayStrategy: parse_gateway_strategy},
    )
    gateway = replace(
        gateway,
        health_url=gateway.health_url.strip(),
        route_strategies=route_strategies,
    )

    checker = load(
        EnvSource(
            prefix="PROXIA_",
            field_mapping={
                F[CheckerSettings].binary: "checker_binary",
                F[CheckerSettings].work_dir: "checker_dir",
                F[CheckerSettings].check_url: "check_url",
                F[CheckerSettings].timeout_s: "check_timeout_s",
                F[CheckerSettings].connect_timeout_s: "check_connect_timeout_s",
                F[CheckerSettings].concurrency: "check_concurrency",
                F[CheckerSettings].fetch_concurrency: "checker_fetch_concurrency",
                F[CheckerSettings].run_timeout_s: "checker_run_timeout_s",
                F[CheckerSettings].max_proxies_per_source: "checker_max_proxies_per_source",
                F[CheckerSettings].max_candidates_per_protocol: "checker_max_candidates",
                F[CheckerSettings].max_sources_per_cycle: "checker_max_sources_per_cycle",
                F[CheckerSettings].extra_http_urls: "checker_extra_http_urls",
                F[CheckerSettings].extra_socks5_urls: "checker_extra_socks5_urls",
            },
        ),
        schema=CheckerSettings,
        type_loaders=cast("TypeLoaderMap", {UrlList: parse_url_list}),
    )
    prechecked = load(EnvSource(prefix="PROXIA_PRECHECKED_"), schema=PrecheckedSettings)
    classification = load(EnvSource(prefix="PROXIA_CLASSIFICATION_"), schema=ClassificationSettings)
    judge = load(EnvSource(prefix="PROXIA_JUDGE_"), schema=JudgeSettings)
    root = load(
        EnvSource(prefix="PROXIA_"),
        schema=_RootEnv,
        type_loaders=cast("TypeLoaderMap", {Countries: parse_countries}),
    )

    return UpdaterSettings(
        api=api,
        gateway=gateway,
        checker=checker,
        prechecked=prechecked,
        classification=classification,
        judge=judge,
        status_path=root.status_path,
        status_max_age_s=root.status_max_age_s,
        check_interval_s=root.check_interval_s,
        scrape_interval_s=root.scrape_interval_s,
        retry_interval_s=root.retry_interval_s,
        max_upstreams_per_profile=root.max_upstreams,
        low_pool_threshold=root.low_pool_threshold,
        pool_snapshot_max_age_s=root.pool_snapshot_max_age_s,
        db_path=root.db_path,
        proxy_ttl_s=root.proxy_ttl_s,
        known_live_max_age_s=root.known_live_max_age_s,
        countries=root.countries,
        log_json=root.log_json,
    )


def validate_gateway_settings(gateway: GatewaySettings, api: ApiSettings) -> None:
    if not gateway.password or any(ch.isspace() for ch in gateway.password):
        raise ValueError("Gateway password is required and must not contain whitespace")
    if not api.token or any(ch.isspace() for ch in api.token):
        raise ValueError("API bearer token is required and must not contain whitespace")
    if not gateway.health_url.strip():
        raise ValueError("Gateway health-check URL must not be empty")
    if gateway.max_failed_times < 1:
        raise ValueError("Gateway max_failed_times must be >= 1")
    if gateway.health_interval_s <= 0:
        raise ValueError("Gateway health_interval_s must be positive")
    if gateway.health_timeout_ms < 1:
        raise ValueError("Gateway health timeout must be positive")
    if gateway.health_timeout_ms >= gateway.health_interval_s * 1000:
        raise ValueError("Gateway health_timeout_ms must be less than health_interval_s")
    if gateway.tolerance_ms < 0:
        raise ValueError("Gateway tolerance_ms must be >= 0")
