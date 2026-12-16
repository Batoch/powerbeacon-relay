"""Encryption at rest for device power credentials (BMC passwords and the like).

The keys come from CREDENTIALS_ENCRYPTION_KEY: one Fernet key, or several
separated by commas to rotate them. The first key encrypts; every key can
decrypt. The key derived from JWT_SECRET is always tried last, so secrets
stored before CREDENTIALS_ENCRYPTION_KEY was set stay readable; they are
encrypted with the configured key once they are entered again.
"""

from __future__ import annotations

import base64
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from powerbeacon.core.config import parse_encryption_keys, settings


class CredentialsUnreadableError(Exception):
    """Stored credentials cannot be decrypted with the current keys."""


def _derived_key(jwt_secret: str) -> bytes:
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"powerbeacon-device-credentials-v1",
    ).derive(jwt_secret.encode())
    return base64.urlsafe_b64encode(derived)


@lru_cache(maxsize=1)
def _fernet() -> MultiFernet:
    keys = [key.encode() for key in parse_encryption_keys(settings.credentials_encryption_key)]
    derived = _derived_key(settings.jwt_secret)
    if derived not in keys:
        keys.append(derived)
    return MultiFernet([Fernet(key) for key in keys])


def encrypt_secrets(secrets: dict[str, str]) -> str | None:
    """Encrypt a secrets dict; None when there is nothing to store."""
    if not secrets:
        return None
    return _fernet().encrypt(json.dumps(secrets, sort_keys=True).encode()).decode()


def decrypt_secrets(token: str | None) -> dict[str, str]:
    if not token:
        return {}
    try:
        secrets = json.loads(_fernet().decrypt(token.encode()))
    except (InvalidToken, ValueError) as exc:
        raise CredentialsUnreadableError(
            "Stored device credentials cannot be decrypted; enter them again."
        ) from exc
    if not isinstance(secrets, dict):
        raise CredentialsUnreadableError(
            "Stored device credentials are malformed; enter them again."
        )
    return secrets
