"""Shared FastAPI dependencies: authentication, pagination, rate limiting."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import TokenError, decode_token
from app.models.user import User, UserRole

# auto_error=False so a missing header produces our own 401 with a useful
# message rather than FastAPI's bare "Not authenticated".
bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[AsyncSession, Depends(get_db)]

_UNAUTHORIZED_HEADERS = {"WWW-Authenticate": "Bearer"}


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    db: DbSession,
) -> User:
    """Resolve the authenticated user from the bearer token."""
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="An Authorization header with a bearer token is required.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    try:
        payload = decode_token(credentials.credentials, "access")
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired token: {exc}",
            headers=_UNAUTHORIZED_HEADERS,
        ) from exc

    user = await db.get(User, payload["sub"])
    if user is None:
        # The token is validly signed but its subject no longer exists — a
        # deleted account holding a still-valid token.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account no longer exists.",
            headers=_UNAUTHORIZED_HEADERS,
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def get_current_admin(user: CurrentUser) -> User:
    """Require an administrator."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action requires administrator access.",
        )
    return user


CurrentAdmin = Annotated[User, Depends(get_current_admin)]


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Case-insensitive email lookup.

    Emails are stored lowercased on registration, so this normalises the input
    rather than using a function index.
    """
    result = await db.execute(select(User).where(User.email == email.lower().strip()))
    return result.scalar_one_or_none()


class _RateLimitWindow:
    """Sliding-window counters for one rate-limit scope.

    In-process state, adequate for a single-process deployment and for
    demonstration. It does not hold across workers — put a real gateway
    (nginx, Cloudflare, an API gateway) in front for production.
    """

    def __init__(self, requests: int, window_seconds: int, scope: str) -> None:
        self.requests = requests
        self.window = window_seconds
        self.scope = scope
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _client_key(self, request: Request) -> str:
        # Prefer the authenticated subject: limiting by IP alone penalises
        # everyone behind one institutional NAT.
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            try:
                payload = decode_token(auth.removeprefix("Bearer "), "access")
                return f"{self.scope}:user:{payload['sub']}"
            except TokenError:
                pass

        client_host = request.client.host if request.client else "unknown"
        return f"{self.scope}:ip:{client_host}"

    def check(self, request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return

        key = self._client_key(request)
        now = time.monotonic()
        window_start = now - self.window

        hits = self._hits[key]
        while hits and hits[0] < window_start:
            hits.popleft()

        if len(hits) >= self.requests:
            retry_after = int(self.window - (now - hits[0])) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded: {self.requests} requests per "
                    f"{self.window}s. Try again in {retry_after}s."
                ),
                headers={"Retry-After": str(retry_after)},
            )

        hits.append(now)

        # Bound memory: without this, a scan across many IPs grows the dict
        # forever. Drop keys whose windows have fully expired.
        if len(self._hits) > 4096:
            stale = [
                existing_key
                for existing_key, existing_hits in self._hits.items()
                if not existing_hits or existing_hits[-1] < window_start
            ]
            for existing_key in stale:
                del self._hits[existing_key]


def rate_limiter(
    requests: int, window_seconds: int, scope: str
) -> Callable[[Request], Awaitable[None]]:
    """Build a rate-limit dependency for one scope.

    Returns a closure rather than a callable class instance deliberately.
    This module uses `from __future__ import annotations`, so every annotation
    is a string at runtime, and FastAPI resolves those strings using the
    callable's `__globals__`. A class instance has no `__globals__`, so
    `request: Request` stayed an unresolved ForwardRef and FastAPI silently
    treated it as a *query parameter* named "request" — making every
    rate-limited endpoint reject valid bodies with "field required". A
    module-level closure carries `__globals__` and resolves correctly.
    """
    window = _RateLimitWindow(requests, window_seconds, scope)

    async def dependency(request: Request) -> None:
        window.check(request)

    return dependency


general_rate_limit = rate_limiter(
    settings.RATE_LIMIT_REQUESTS, settings.RATE_LIMIT_WINDOW_SECONDS, "general"
)
upload_rate_limit = rate_limiter(
    settings.RATE_LIMIT_UPLOAD_REQUESTS, settings.RATE_LIMIT_WINDOW_SECONDS, "upload"
)
auth_rate_limit = rate_limiter(10, 60, "auth")


class Pagination:
    """Validated page/page_size query parameters."""

    def __init__(self, page: int = 1, page_size: int = 20) -> None:
        if page < 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="page must be 1 or greater.",
            )
        # Cap the page size: an unbounded one lets a single request pull the
        # whole table.
        if not 1 <= page_size <= 100:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="page_size must be between 1 and 100.",
            )

        self.page = page
        self.page_size = page_size
        self.offset = (page - 1) * page_size


PaginationDep = Annotated[Pagination, Depends(Pagination)]


__all__ = [
    "CurrentAdmin",
    "CurrentUser",
    "DbSession",
    "Pagination",
    "PaginationDep",
    "UserRole",
    "auth_rate_limit",
    "general_rate_limit",
    "get_current_admin",
    "get_current_user",
    "get_user_by_email",
    "upload_rate_limit",
]
