"""Authentication routes — registration, login, refresh, profile.

JWT-based, as specified in synopsis objective 6.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import (
    CurrentUser,
    DbSession,
    auth_rate_limit,
    get_user_by_email,
)
from app.core.config import settings
from app.core.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    token_expiry_seconds,
    verify_password,
)
from app.models.user import User, UserRole
from app.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# Account lockout after repeated failures, to blunt credential stuffing.
_MAX_FAILED_LOGINS = 8
_LOCKOUT_MINUTES = 15


def _issue_tokens(user: User) -> TokenResponse:
    access = create_access_token(
        user.id, extra_claims={"email": user.email, "role": user.role}
    )
    return TokenResponse(
        access_token=access,
        refresh_token=create_refresh_token(user.id),
        expires_in=token_expiry_seconds(),
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(auth_rate_limit)],
    summary="Create an account",
)
async def register(payload: RegisterRequest, db: DbSession) -> TokenResponse:
    """Register a reviewer account and return a token pair."""
    email = payload.email.lower().strip()

    if await get_user_by_email(db, email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
        organization=payload.organization,
        role=UserRole.REVIEWER.value,
        last_login_at=datetime.now(UTC),
    )

    db.add(user)
    await db.commit()
    await db.refresh(user)

    logger.info("Registered new user %s", email)
    return _issue_tokens(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(auth_rate_limit)],
    summary="Sign in",
)
async def login(payload: LoginRequest, db: DbSession) -> TokenResponse:
    """Authenticate and return a token pair."""
    user = await get_user_by_email(db, payload.email)

    # One message for both "no such user" and "wrong password": distinguishing
    # them turns the login form into an account-enumeration oracle.
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect email address or password.",
    )

    if user is None:
        # Hash anyway, so a missing account does not return measurably faster
        # than a wrong password.
        verify_password(payload.password, "$2b$12$" + "x" * 53)
        raise invalid

    if user.locked_until is not None:
        locked_until = user.locked_until
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=UTC)
        if locked_until > datetime.now(UTC):
            remaining = int((locked_until - datetime.now(UTC)).total_seconds() / 60) + 1
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=(
                    "This account is temporarily locked after repeated failed "
                    f"sign-in attempts. Try again in {remaining} minute(s)."
                ),
            )

    if not verify_password(payload.password, user.hashed_password):
        user.failed_login_count += 1
        if user.failed_login_count >= _MAX_FAILED_LOGINS:
            user.locked_until = datetime.now(UTC) + timedelta(minutes=_LOCKOUT_MINUTES)
            user.failed_login_count = 0
            logger.warning("Locked account %s after repeated failures", user.email)
        await db.commit()
        raise invalid

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated.",
        )

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(user)

    return _issue_tokens(user)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(auth_rate_limit)],
    summary="Exchange a refresh token for a new access token",
)
async def refresh(payload: RefreshRequest, db: DbSession) -> TokenResponse:
    """Mint a new token pair from a valid refresh token."""
    try:
        claims = decode_token(payload.refresh_token, "refresh")
    except TokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired refresh token: {exc}",
        ) from exc

    user = await db.get(User, claims["sub"])
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This account is no longer active.",
        )

    return _issue_tokens(user)


@router.get("/me", response_model=UserResponse, summary="Current user profile")
async def me(user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    # Both are required for a 204: FastAPI would otherwise infer a response
    # model from the `-> None` annotation, and a 204 must not carry a body.
    response_class=Response,
    response_model=None,
    summary="Sign out",
)
async def logout(_user: CurrentUser) -> None:
    """Sign out.

    JWTs are stateless, so this endpoint cannot invalidate an already-issued
    token — the client discards it. It exists so the frontend has one call to
    make, and so a future token-denylist implementation has a place to live.
    Access tokens expire after
    `ACCESS_TOKEN_EXPIRE_MINUTES`, which bounds the exposure.
    """
    return None


@router.get(
    "/config",
    summary="Public auth configuration",
    response_model=dict,
)
async def auth_config() -> dict[str, object]:
    """Client-facing auth settings, so the UI need not hardcode the policy."""
    return {
        "password_min_length": settings.PASSWORD_MIN_LENGTH,
        "access_token_expires_in": token_expiry_seconds(),
        "registration_enabled": True,
    }
