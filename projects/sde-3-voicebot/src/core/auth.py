"""
Authentication and authorization dependencies for FastAPI routes (Week 3 Final Completion).

Supports HTTP Bearer tokens and HTTP Basic auth using constant-time comparison,
deriving the verified user identity and permissions from the authentication context
rather than trusting request-body fields.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hmac
import os
import secrets
from typing import Dict, FrozenSet, Optional

from fastapi import Depends, HTTPException, Request, status


@dataclass(frozen=True)
class AuthenticatedUser:
    """Verified user identity and granted authorization permissions."""

    username: str
    identity: str
    role: str
    permissions: FrozenSet[str]


def _get_env_password(env_var: str) -> Optional[str]:
    """Read credential strictly from environment; returns None (fail closed) if unset."""
    value = os.environ.get(env_var)
    return value if value else None


# Local users configured strictly via environment variables (no hardcoded fallback passwords).
LOCAL_USERS: Dict[str, Dict[str, object]] = {
    "reviewer": {
        "password_env": "W4_REVIEWER_PASSWORD",
        "identity": "Suhani A (local-reviewer)",
        "role": "reviewer",
        "permissions": frozenset(
            {"session:read", "session:write", "proposal:approve", "proposal:reject", "proposal:execute"}
        ),
    },
    "admin": {
        "password_env": "W4_ADMIN_PASSWORD",
        "identity": "Admin (local-operator)",
        "role": "admin",
        "permissions": frozenset(
            {"session:read", "session:write", "proposal:approve", "proposal:reject", "proposal:execute"}
        ),
    },
    "viewer": {
        "password_env": "W4_VIEWER_PASSWORD",
        "identity": "Observer (read-only)",
        "role": "viewer",
        "permissions": frozenset({"session:read"}),
    },
}

# Pre-seeded local bearer tokens for programmatic / test clients
SESSION_REVIEWER_TOKEN = os.environ.get("W4_SESSION_AUTH_TOKEN") or secrets.token_hex(24)
SESSION_VIEWER_TOKEN = secrets.token_hex(24)

ACTIVE_BEARER_TOKENS: Dict[str, AuthenticatedUser] = {
    SESSION_REVIEWER_TOKEN: AuthenticatedUser(
        username="reviewer",
        identity=str(LOCAL_USERS["reviewer"]["identity"]),
        role="reviewer",
        permissions=LOCAL_USERS["reviewer"]["permissions"],  # type: ignore[arg-type]
    ),
    SESSION_VIEWER_TOKEN: AuthenticatedUser(
        username="viewer",
        identity=str(LOCAL_USERS["viewer"]["identity"]),
        role="viewer",
        permissions=LOCAL_USERS["viewer"]["permissions"],  # type: ignore[arg-type]
    ),
}


def verify_authorization_header(auth_header: Optional[str]) -> Optional[AuthenticatedUser]:
    """Verify Authorization header (Bearer or Basic) and return AuthenticatedUser or None."""
    header = (auth_header or "").strip()
    if not header:
        return None

    if header.startswith("Bearer "):
        token = header[7:].strip()
        if not token:
            return None
        for valid_token, user in ACTIVE_BEARER_TOKENS.items():
            if hmac.compare_digest(token, valid_token):
                return user
        return None

    if header.startswith("Basic "):
        encoded = header[6:].strip()
        try:
            decoded = base64.b64decode(encoded).decode("utf-8")
            username, password = decoded.split(":", 1)
        except Exception:
            return None
        rec = LOCAL_USERS.get(username)
        expected_pw = _get_env_password(str(rec["password_env"])) if rec else None
        if rec and expected_pw is not None and hmac.compare_digest(password, expected_pw):
            return AuthenticatedUser(
                username=username,
                identity=str(rec["identity"]),
                role=str(rec["role"]),
                permissions=rec["permissions"],  # type: ignore[arg-type]
            )
        return None

    return None


async def require_authenticated_user(request: Request) -> AuthenticatedUser:
    """FastAPI dependency enforcing valid authentication (HTTP 401 on missing/invalid credentials)."""
    user = verify_authorization_header(request.headers.get("Authorization"))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: missing or invalid credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_permission(permission: str):
    """FastAPI dependency factory enforcing an authorization permission (HTTP 403 if lacking)."""

    async def _dependency(user: AuthenticatedUser = Depends(require_authenticated_user)) -> AuthenticatedUser:
        if permission not in user.permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Forbidden: '{user.identity}' does not have '{permission}' permission.",
            )
        return user

    return _dependency
