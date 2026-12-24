import asyncio
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Query, Request, Response, status

from proxia.api.mihomo import MihomoProvider, YamlResponse, build_clash_subscription, build_mihomo_provider
from proxia.api.schemas import (
    NO_STORE_HEADERS,
    ApiError,
    CountryProfileQuery,
    ErrorResponse,
    FeedbackOutcome,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    ProviderQuery,
    ProxyQuery,
    ProxyResponse,
)
from proxia.api.service import ProxyService
from proxia.gateway.controller import MihomoController, providers_for_entries
from proxia.settings import UpdaterSettings

router = APIRouter(route_class=DishkaRoute)


@router.get(
    "/v1/proxy",
    response_model=ProxyResponse,
    summary="Get live proxy",
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse, "description": "Invalid parameters"},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ErrorResponse, "description": "No proxy available"},
    },
)
async def get_proxy(
    query: Annotated[ProxyQuery, Query()],
    response: Response,
    service: FromDishka[ProxyService],
) -> ProxyResponse:
    country = query.country or service.countries[0]
    if country not in service.countries:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            error="country_not_allowed",
            country=country,
            countries=list(service.countries),
        )
    excluded = query.excluded_set
    entry = await service.select(
        country=country,
        profile=query.profile,
        protocol=query.protocol,
        anonymity=query.anonymity,
        exclude=excluded,
        session=query.session,
        domain=query.domain,
    )
    if entry is None:
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            error="no_proxy",
            country=country,
            profile=query.profile.value,
            protocol=query.protocol.value if query.protocol is not None else None,
            anonymity=query.anonymity.value if query.anonymity is not None else None,
            exclude=sorted(excluded),
        )
    response.headers["Cache-Control"] = NO_STORE_HEADERS["Cache-Control"]
    return ProxyResponse.from_entry(entry, country=country, profile=query.profile)


@router.get(
    "/v1/mihomo.yaml",
    response_model=MihomoProvider,
    response_model_exclude_none=True,
    response_class=YamlResponse,
    summary="Get mihomo provider YAML",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "description": "Invalid parameters",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}},
        },
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "description": "No proxy available",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}},
        },
    },
)
async def get_mihomo_provider(
    query: Annotated[ProviderQuery, Query()],
    response: Response,
    service: FromDishka[ProxyService],
) -> MihomoProvider:
    country = query.country or service.countries[0]
    if country not in service.countries:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            error="country_not_allowed",
            country=country,
            countries=list(service.countries),
        )
    entries = service.provider_entries(
        country=country,
        profile=query.profile,
        protocol=query.protocol,
        anonymity=query.anonymity,
    )
    if not entries:
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            error="no_proxy",
            country=country,
            profile=query.profile.value,
            protocol=query.protocol.value if query.protocol is not None else None,
            anonymity=query.anonymity.value if query.anonymity is not None else None,
        )
    response.headers["Cache-Control"] = NO_STORE_HEADERS["Cache-Control"]
    return build_mihomo_provider(entries, country=country, profile=query.profile)


@router.get(
    "/v1/clash.yaml",
    response_class=YamlResponse,
    summary="Get Clash / FlClash subscription YAML",
    responses={
        status.HTTP_400_BAD_REQUEST: {
            "description": "Invalid parameters",
            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}},
        },
    },
)
async def get_clash_subscription(
    query: Annotated[CountryProfileQuery, Query()],
    request: Request,
    response: Response,
    service: FromDishka[ProxyService],
    settings: FromDishka[UpdaterSettings],
) -> dict[str, object]:
    country = query.country or service.countries[0]
    if country not in service.countries:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            error="country_not_allowed",
            country=country,
            countries=list(service.countries),
        )
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    netloc = (
        request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc)).split(",")[0].strip()
    )
    hostname = netloc.split(":", 1)[0]
    response.headers["Cache-Control"] = NO_STORE_HEADERS["Cache-Control"]
    return build_clash_subscription(
        base_url=f"{scheme}://{netloc}",
        host=hostname,
        token=settings.api.token,
        country=country,
        health_url=settings.gateway.health_url,
    )


def domain_matches(conn_host: str, target_domain: str) -> bool:
    return bool(conn_host) and (conn_host == target_domain or conn_host.endswith(f".{target_domain}"))


@router.post(
    "/v1/feedback",
    response_model=FeedbackResponse,
    summary="Report proxy outcome",
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse, "description": "Invalid payload"},
    },
)
async def post_feedback(
    payload: FeedbackRequest,
    response: Response,
    service: FromDishka[ProxyService],
    controller: FromDishka[MihomoController | None],
) -> FeedbackResponse:
    domain = payload.domain
    is_blocked = payload.outcome in (FeedbackOutcome.BLOCKED, FeedbackOutcome.CAPTCHA) or (
        payload.status_code in (403, 429) and payload.outcome is not FeedbackOutcome.OK
    )

    matched_entries = service.pool.find_proxy(payload.proxy) if payload.proxy else []
    matched_conn_ids: list[str] = []
    matched_chain_names: list[str] = []

    if controller is not None and (not payload.proxy or is_blocked):
        connections = await controller.get_connections()
        for conn in connections:
            if not domain_matches(conn.host, domain):
                continue
            matched_conn_ids.append(conn.id)
            matched_chain_names.extend(conn.chains)
            if not payload.proxy:
                for chain_name in conn.chains:
                    for entry in service.pool.find_proxy(chain_name):
                        if entry not in matched_entries:
                            matched_entries.append(entry)

    degraded = False
    for entry in matched_entries:
        if payload.outcome is FeedbackOutcome.OK and not is_blocked:
            service.pool.record_health(entry.proxy, healthy=True)
            service.pool.record_domain_outcome(entry.proxy, domain, healthy=True)
        elif is_blocked:
            service.pool.quarantine_domain(entry.proxy, domain)
            degraded = True
        else:
            record = service.pool.record_health(entry.proxy, healthy=False)
            service.pool.record_domain_outcome(entry.proxy, domain, healthy=False)
            service.health[(entry.proxy.key, entry.exit_ip)] = False
            if record.cooldown_until > 0.0:
                degraded = True

    closed_connections = 0
    updated_providers: list[str] = []
    if controller is not None:
        if is_blocked and matched_conn_ids:
            close_results = await asyncio.gather(
                *(controller.close_connection(conn_id) for conn_id in matched_conn_ids)
            )
            closed_connections = sum(1 for ok in close_results if ok)
        if is_blocked or degraded:
            provider_names = providers_for_entries(matched_entries, chain_names=matched_chain_names)
            if provider_names:
                update_results = await asyncio.gather(*(controller.update_provider(name) for name in provider_names))
                updated_providers.extend(name for name, ok in zip(provider_names, update_results, strict=True) if ok)

    response.headers["Cache-Control"] = NO_STORE_HEADERS["Cache-Control"]
    return FeedbackResponse(
        domain=domain,
        outcome=payload.outcome,
        matched_proxies=[entry.proxy.key for entry in matched_entries],
        closed_connections=closed_connections,
        updated_providers=updated_providers,
    )


@router.get(
    "/healthz",
    response_model=HealthResponse,
    summary="Health check",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": HealthResponse, "description": "Pool is empty"},
    },
)
async def healthz(response: Response, service: FromDishka[ProxyService]) -> HealthResponse:
    response.headers["Cache-Control"] = NO_STORE_HEADERS["Cache-Control"]
    live = service.live
    if live == 0:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="empty", live=0)
    return HealthResponse(status="ok", live=live)
