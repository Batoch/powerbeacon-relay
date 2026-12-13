import datetime as dt
import hashlib
import secrets
from typing import Any

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from pwdlib.hashers.bcrypt import BcryptHasher

from powerbeacon.core import settings

password_hash = PasswordHash(
    (
        Argon2Hasher(),
        BcryptHasher(),
    )
)


ALGORITHM = "HS256"


def create_access_token(subject: str | Any, expires_delta: dt.timedelta) -> str:
    expire = dt.datetime.now(dt.UTC) + expires_delta
    to_encode = {"exp": expire, "sub": str(subject)}
    encoded_jwt = jwt.encode(to_encode, settings.jwt_secret, algorithm=ALGORITHM)
    return encoded_jwt


def verify_password(plain_password: str, hashed_password: str) -> tuple[bool, str | None]:
    return password_hash.verify_and_update(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    return password_hash.hash(password)


def generate_secret_token() -> str:
    """Return a new random secret suitable for agent and enrollment tokens."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Hash a high-entropy secret token for storage and lookup.

    Tokens are 256-bit random values, so a fast unsalted hash is enough: it lets the
    backend look a token up by its hash without ever storing the clear value.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
