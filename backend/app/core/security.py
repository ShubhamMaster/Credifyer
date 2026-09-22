"""Password hashing and JWT issuance/validation.

Uses `bcrypt` directly rather than passlib: passlib 1.7.x reads
`bcrypt.__about__.__version__`, which bcrypt 4.x removed, producing a noisy
spurious warning on every hash. The direct API is also a smaller surface.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import bcrypt
import jwt
from jwt.exceptions import InvalidTokenError

from app.core.config import settings

TokenType = Literal["access", "refresh"]

# bcrypt silently truncates input at 72 bytes. Long passphrases would then
# collide on their first 72 bytes, so pre-hash to a fixed-length digest first.
_BCRYPT_MAX_BYTES = 72


def _prehash(password: str) -> bytes:
    """Reduce a password to a fixed-width value safe for bcrypt.

    SHA-256 -> base64 keeps the result well under bcrypt's 72-byte limit while
    preserving full entropy of the original passphrase.
    """
    import base64

    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest)  # 44 bytes, < 72


def hash_password(password: str) -> str:
    """Hash a plaintext password for storage."""
    salt = bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)
    return bcrypt.hashpw(_prehash(password), salt).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Check a plaintext password against a stored hash.

    Returns False rather than raising on a malformed hash, so a corrupted row
    cannot turn a failed login into a 500.
    """
    try:
        return bcrypt.checkpw(_prehash(password), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


class PasswordPolicyError(ValueError):
    """Raised when a password fails the configured complexity policy."""


def validate_password_strength(password: str) -> None:
    """Enforce the password policy, raising PasswordPolicyError on failure."""
    problems: list[str] = []

    if len(password) < settings.PASSWORD_MIN_LENGTH:
        problems.append(
            f"be at least {settings.PASSWORD_MIN_LENGTH} characters long"
        )
    if not any(char.isupper() for char in password):
        problems.append("contain an uppercase letter")
    if not any(char.islower() for char in password):
        problems.append("contain a lowercase letter")
    if not any(char.isdigit() for char in password):
        problems.append("contain a digit")

    if problems:
        raise PasswordPolicyError("Password must " + ", ".join(problems) + ".")


# --------------------------------------------------------------------- JWT ---


def _create_token(
    subject: str,
    token_type: TokenType,
    expires_delta: timedelta,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type,
        "iat": now,
        "nbf": now,
        "exp": now + expires_delta,
        # Unique token id — lets individual tokens be revoked/audited later.
        "jti": uuid.uuid4().hex,
        "iss": settings.APP_NAME,
    }
    if extra_claims:
        # Reserved claims are set above and must not be overridable by callers.
        reserved = {"sub", "type", "iat", "nbf", "exp", "jti", "iss"}
        payload.update(
            {k: v for k, v in extra_claims.items() if k not in reserved}
        )

    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_access_token(
    subject: str, extra_claims: dict[str, Any] | None = None
) -> str:
    """Short-lived token presented on every authenticated request."""
    return _create_token(
        subject,
        "access",
        timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        extra_claims,
    )


def create_refresh_token(subject: str) -> str:
    """Long-lived token used only to mint new access tokens."""
    return _create_token(
        subject, "refresh", timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )


class TokenError(Exception):
    """Raised when a token is missing, malformed, expired or of a wrong type."""


def decode_token(token: str, expected_type: TokenType) -> dict[str, Any]:
    """Decode and validate a JWT, returning its claims.

    `expected_type` is enforced explicitly: without it a refresh token would be
    accepted as an access token, silently extending session lifetime to days.
    """
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            issuer=settings.APP_NAME,
            options={"require": ["exp", "sub", "type", "iat"]},
        )
    except InvalidTokenError as exc:
        raise TokenError(str(exc)) from exc

    if payload.get("type") != expected_type:
        raise TokenError(
            f"Expected a {expected_type} token, got {payload.get('type')!r}."
        )
    return payload


def token_expiry_seconds() -> int:
    """Access-token lifetime in seconds, for the `expires_in` response field."""
    return settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60


# ------------------------------------------------------------- misc helpers ---


def constant_time_equals(left: str, right: str) -> bool:
    """Timing-safe string comparison for secrets (API keys, tokens)."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def sha256_hex(data: bytes) -> str:
    """SHA-256 digest as lowercase hex — the document integrity fingerprint."""
    return hashlib.sha256(data).hexdigest()
