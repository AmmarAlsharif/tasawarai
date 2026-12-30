import logging
from typing import Optional
from uuid import uuid4
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
import jwt
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError, PyJWTError

from app.config import settings
from app.core.supabase import get_service_client

logger = logging.getLogger(__name__)


security = HTTPBearer(auto_error=False)

_jwks_client = PyJWKClient(
    f"{settings.CLERK_ISSUER}/.well-known/jwks.json",
    cache_jwk_set=True,
    lifespan=3600,
    timeout=5,
)


# RFC 9068: what Clerk puts in the header of a token it issues to an Agent. Web
# session tokens carry a different type.
_AGENT_TOKEN_TYPES = ("at+jwt", "application/at+jwt")


class User(BaseModel):
    id: str
    email: str


class AgentTokenClaims(BaseModel):
    clerk_user_id: str
    client_id: str


class InvalidAgentTokenError(Exception):
    """The token isn't one Clerk issued to an Agent for this address."""


class SigningKeysUnavailableError(Exception):
    """Clerk's signing keys are needed and can't be fetched, so nothing is verified."""


def is_admin_email(email: str) -> bool:
    if not email or not settings.ADMIN_EMAILS:
        return False

    admin_emails = [
        e.strip().lower()
        for e in settings.ADMIN_EMAILS.split(",")
        if e.strip()
    ]
    return email.lower() in admin_emails


def _auth_error(status_code: int, code: str, message: str) -> HTTPException:
    """Build an HTTPException whose detail matches the ErrorResponse contract."""
    return HTTPException(
        status_code=status_code,
        detail={"error": {"code": code, "message": message, "request_id": str(uuid4())}},
        headers={"WWW-Authenticate": "Bearer"} if status_code == 401 else None,
    )


def _authorized_parties() -> list[str]:
    return [p.strip() for p in settings.CLERK_AUTHORIZED_PARTIES.split(",") if p.strip()]


def resolve_profile(clerk_id: str) -> str:
    """Map a Clerk user id (JWT sub) to the internal profiles.user_id UUID."""
    client = get_service_client()
    result = (
        client.table("profiles")
        .select("user_id")
        .eq("clerk_user_id", clerk_id)
        .execute()
    )
    rows = result.data or []
    if rows and rows[0].get("user_id"):
        return str(rows[0]["user_id"])

    client.table("profiles").upsert(
        {"clerk_user_id": clerk_id},
        on_conflict="clerk_user_id",
        ignore_duplicates=True,
    ).execute()

    result = (
        client.table("profiles")
        .select("user_id")
        .eq("clerk_user_id", clerk_id)
        .execute()
    )
    rows = result.data or []
    if not rows or not rows[0].get("user_id"):
        raise _auth_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Failed to resolve user profile",
        )
    return str(rows[0]["user_id"])


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> User:
    if credentials is None:
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "AUTHENTICATION_REQUIRED",
            "Missing authentication credentials",
        )

    token = credentials.credentials

    try:
        signing_key = _jwks_client.get_signing_key_from_jwt(token)
    except PyJWKClientConnectionError:
        # JWKS endpoint unreachable — a real outage, not a bad token.
        logger.exception("JWKS client failed while verifying token")
        raise _auth_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "SERVICE_UNAVAILABLE",
            "Authentication service unavailable",
        ) from None
    except (PyJWKClientError, PyJWTError):
        # Malformed token, or a kid the JWKS does not know — attacker-controlled
        # input, never a server error.
        logger.warning("Invalid authentication token")
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Invalid authentication token",
        ) from None

    try:
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.CLERK_ISSUER,
            leeway=5,
            options={
                "verify_aud": False,
                "require": ["exp", "nbf", "iat", "iss", "sub"],
            },
        )
    except PyJWTError:
        logger.warning("Invalid authentication token")
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Invalid authentication token",
        ) from None

    azp = payload.get("azp")
    if _is_agent_token(token) or not isinstance(azp, str) or not azp or azp not in _authorized_parties():
        logger.warning("Invalid authentication token")
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Invalid authentication token",
        )

    sub = payload.get("sub")
    email = payload.get("email")
    if (
        not isinstance(sub, str)
        or not sub.strip()
        or not isinstance(email, str)
        or not email.strip()
    ):
        logger.warning("Invalid authentication token")
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Token payload missing required claims",
        )

    try:
        user_id = resolve_profile(sub)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to resolve profile")
        raise _auth_error(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
            "Failed to resolve user profile",
        ) from None

    return User(id=user_id, email=email)


def verify_agent_token(token: str) -> AgentTokenClaims:
    """Check an Agent's bearer token and return who it speaks for.

    Blocks while Clerk's keys are fetched, so call it off the event loop.
    """
    try:
        if not _is_agent_token(token):
            raise InvalidAgentTokenError
        claims = jwt.decode(
            token,
            _jwks_client.get_signing_key_from_jwt(token).key,
            algorithms=["RS256"],
            issuer=settings.CLERK_ISSUER,
            audience=settings.MCP_PUBLIC_URL,
            leeway=5,
            options={"require": ["exp", "iat", "iss", "sub", "aud", "client_id"]},
        )
    except PyJWKClientConnectionError:
        raise SigningKeysUnavailableError from None
    except PyJWTError:
        raise InvalidAgentTokenError from None

    sub, client_id = claims["sub"], claims["client_id"]
    if not sub.strip() or not isinstance(client_id, str) or not client_id.strip():
        raise InvalidAgentTokenError
    return AgentTokenClaims(clerk_user_id=sub, client_id=client_id)


def _is_agent_token(token: str) -> bool:
    return str(jwt.get_unverified_header(token).get("typ")).lower() in _AGENT_TOKEN_TYPES


def get_current_admin_user(user: User = Depends(get_current_user)) -> User:
    if not is_admin_email(user.email):
        raise _auth_error(
            status.HTTP_403_FORBIDDEN,
            "FORBIDDEN",
            "Admin access required",
        )

    return user
