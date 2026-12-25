"""Passwords, tokens and keys."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import string
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=30)
_ALGORITHM = "HS256"
_REF_ALPHABET = string.ascii_lowercase + string.digits


class InvalidTokenError(Exception):
    pass


@dataclass(frozen=True)
class AccessClaims:
    user_id: UUID
    expires_at: datetime


class Passwords:
    """Argon2id with at most two hashes at a time, because each one needs 64 MB."""

    def __init__(self) -> None:
        self._hasher = PasswordHasher()
        self._slots = asyncio.Semaphore(2)
        self._decoy: str | None = None

    async def hash(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self._hasher.hash, password)

    async def verify(self, stored: str | None, password: str) -> bool:
        """Verify against a decoy when the account is unknown, so both cases take the same time."""
        if stored is None:
            if self._decoy is None:
                self._decoy = await self.hash(secrets.token_urlsafe(16))
            await self._matches(self._decoy, password)
            return False
        return await self._matches(stored, password)

    async def _matches(self, stored: str, password: str) -> bool:
        async with self._slots:
            try:
                return await asyncio.to_thread(self._hasher.verify, stored, password)
            except (VerificationError, InvalidHashError):
                return False


def create_access_token(secret: str, user_id: UUID, tenant_id: UUID, role: str, now: datetime) -> str:
    claims = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "role": role,
        "iat": now,
        "exp": now + ACCESS_TOKEN_TTL,
        "jti": str(uuid4()),
    }
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


def decode_access_token(secret: str, token: str, now: datetime) -> AccessClaims:
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "tid", "exp"], "verify_exp": False, "verify_iat": False},
        )
        expires_at = datetime.fromtimestamp(int(claims["exp"]), UTC)
        user_id = UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError, OSError) as error:
        raise InvalidTokenError from error
    if expires_at <= now:
        raise InvalidTokenError
    return AccessClaims(user_id, expires_at)


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def new_public_ref() -> str:
    return "".join(secrets.choice(_REF_ALPHABET) for _ in range(12))


def new_ingest_key(public_ref: str) -> str:
    return f"agk_{public_ref}_{secrets.token_urlsafe(32)}"


def display_prefix(key: str) -> str:
    prefix, public_ref, secret = key.split("_", 2)
    return f"{prefix}_{public_ref}_{secret[:4]}"


def sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def sign(key: str, purpose: str, payload: bytes) -> bytes:
    derived = hmac.new(key.encode(), purpose.encode(), hashlib.sha256).digest()
    return hmac.new(derived, payload, hashlib.sha256).digest()
