from collections.abc import Mapping

import structlog
from dishka import AsyncContainer
from dishka.integrations.fastapi import setup_dishka
from fastapi import APIRouter, Depends, FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from structlog.typing import FilteringBoundLogger

from proxia import __version__
from proxia.api.routes import router
from proxia.api.schemas import NO_STORE_HEADERS, ApiError, ErrorResponse
from proxia.api.security import require_auth
from proxia.settings import UpdaterSettings

logger: FilteringBoundLogger = structlog.get_logger()

HTTP_ERROR_CODES = {
    status.HTTP_404_NOT_FOUND: "not_found",
    status.HTTP_405_METHOD_NOT_ALLOWED: "method_not_allowed",
}


def error_response(
    status_code: int,
    payload: ErrorResponse,
    *,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        content=payload.model_dump(mode="json", exclude_none=True),
        status_code=status_code,
        headers={**dict(headers or {}), **NO_STORE_HEADERS},
    )


async def handle_api_error(_request: Request, exc: ApiError) -> Response:
    return error_response(exc.status_code, exc.payload, headers=exc.headers)


async def handle_validation_error(_request: Request, exc: RequestValidationError) -> Response:
    for error in exc.errors():
        loc = error.get("loc") or ()
        field = loc[-1] if loc else None
        raw_input = str(error.get("input", ""))
        if field == "profile":
            return error_response(
                status.HTTP_400_BAD_REQUEST, ErrorResponse(error="invalid_profile", profile=raw_input)
            )
        if field == "protocol":
            return error_response(
                status.HTTP_400_BAD_REQUEST, ErrorResponse(error="invalid_protocol", protocol=raw_input)
            )
    return error_response(status.HTTP_400_BAD_REQUEST, ErrorResponse(error="invalid_request"))


async def handle_http_error(_request: Request, exc: StarletteHTTPException) -> Response:
    code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
    return error_response(exc.status_code, ErrorResponse(error=code), headers=exc.headers)


async def handle_unexpected_error(_request: Request, exc: Exception) -> Response:
    logger.error("Proxia API request failed", error=str(exc), exc_info=exc)
    return error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, ErrorResponse(error="internal_error"))


def create_app(
    *,
    settings: UpdaterSettings,
    container: AsyncContainer,
) -> FastAPI:
    api_token = settings.api.token
    if not api_token:
        raise ValueError("PROXIA_API_TOKEN is required")
    expected_token = api_token.encode("utf-8")

    app = FastAPI(
        title="Proxia API",
        version=__version__,
        description="Shared proxy pool HTTP API.",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(require_auth(expected_token))],
    )
    setup_dishka(container, app)

    docs_router = APIRouter(include_in_schema=False)

    @docs_router.get("/openapi.json")
    async def openapi_schema() -> JSONResponse:
        return JSONResponse(app.openapi())

    @docs_router.get("/docs")
    async def swagger_ui() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - Swagger UI")

    @docs_router.get("/redoc")
    async def redoc_ui() -> HTMLResponse:
        return get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")

    app.add_exception_handler(ApiError, handle_api_error)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(RequestValidationError, handle_validation_error)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(StarletteHTTPException, handle_http_error)  # ty: ignore[invalid-argument-type]
    app.add_exception_handler(Exception, handle_unexpected_error)
    app.include_router(docs_router)
    app.include_router(router)
    return app
