"""Encryption at rest for device power credentials (BMC passwords and the like)."""

from __future__ import annotations

import base64
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from powerbeacon.core.config import settings


class CredentialsUnreadableError(Exception):
    """Stored credentials cannot be decrypted with the current key."""


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    if settings.credentials_encryption_key:
        return Fernet(settings.credentials_encryption_key.encode())
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"powerbeacon-device-credentials-v1",
    ).derive(settings.jwt_secret.encode())
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secrets(secrets: dict[str, str]) -> str | None:
    """Encrypt a secrets dict; None when there is nothing to store."""
    if not secrets:
        return None
    return _fernet().encrypt(json.dumps(secrets, sort_keys=True).encode()).decode()


def decrypt_secrets(token: str | None) -> dict[str, str]:
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        raise CredentialsUnreadableError(
            "Stored device credentials cannot be decrypted; enter them again."
        ) from exc
