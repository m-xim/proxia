import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import HTTPException, Request, Security, status
from fastapi.security import APIKeyQuery, HTTPAuthorizationCredentials, HTTPBasic, HTTPBearer

from proxia.api.schemas import ApiError

bearer_scheme = HTTPBearer(auto_error=False)
basic_scheme = HTTPBasic(auto_error=False)
query_scheme = APIKeyQuery(name="token", auto_error=False)


def require_auth(expected_token: bytes) -> Callable[..., Awaitable[None]]:
    async def verify_auth(
        request: Request,
        query_token: Annotated[str | None, Security(query_scheme)],
        bearer: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
    ) -> None:
        if query_token and secrets.compare_digest(query_token.encode("utf-8"), expected_token):
            return
        if bearer is not None and secrets.compare_digest(bearer.credentials.encode("utf-8"), expected_token):
            return
        try:
            basic = await basic_scheme(request)
        except HTTPException:
            basic = None
        if basic is not None:
            candidate = basic.password or basic.username
            if candidate and secrets.compare_digest(candidate.encode("utf-8"), expected_token):
                return
        accept = request.headers.get("accept", "")
        challenge = 'Basic realm="Proxia"' if "text/html" in accept else "Bearer"
        raise ApiError(
            status.HTTP_401_UNAUTHORIZED,
            error="unauthorized",
            headers={"WWW-Authenticate": challenge},
        )

    return verify_auth
