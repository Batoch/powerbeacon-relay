"""Encryption keys of the device power secrets (CREDENTIALS_ENCRYPTION_KEY)."""

import uuid
from collections.abc import Callable, Iterator

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session

from powerbeacon.core import credentials
from powerbeacon.core.config import Settings, parse_encryption_keys, settings
from powerbeacon.core.credentials import (
    CredentialsUnreadableError,
    decrypt_secrets,
    encrypt_secrets,
)
from powerbeacon.core.db import engine
from powerbeacon.models import Device
from tests.helpers import connected, new_agent
from tests.test_power_plugins import BOTH_PLUGINS, create_redfish_device

SECRETS = {"password": "calvin"}


@pytest.fixture
def keys(monkeypatch) -> Iterator[Callable[..., None]]:
    """Set CREDENTIALS_ENCRYPTION_KEY / JWT_SECRET as the running app would see them."""

    def use(encryption_key: str = "", jwt_secret: str | None = None) -> None:
        monkeypatch.setattr(settings, "credentials_encryption_key", encryption_key)
        if jwt_secret is not None:
            monkeypatch.setattr(settings, "jwt_secret", jwt_secret)
        credentials._fernet.cache_clear()

    yield use
    credentials._fernet.cache_clear()


def test_invalid_key_is_refused_at_startup(monkeypatch):
    monkeypatch.setenv("CREDENTIALS_ENCRYPTION_KEY", "not-a-fernet-key")
    with pytest.raises(ValueError, match="key 1 is not a valid Fernet key"):
        Settings()


def test_keys_are_split_on_commas_and_trimmed():
    first, second = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    assert parse_encryption_keys(f" {first} , {second},") == [first, second]
    assert parse_encryption_keys("") == []
    with pytest.raises(ValueError, match="key 2"):
        parse_encryption_keys(f"{first},nope")


def test_secrets_round_trip_with_a_configured_key(keys):
    key = Fernet.generate_key().decode()
    keys(key)
    token = encrypt_secrets(SECRETS)
    assert "calvin" not in token
    assert Fernet(key.encode()).decrypt(token.encode())
    assert decrypt_secrets(token) == SECRETS


def test_secrets_stored_before_the_key_was_set_stay_readable(keys):
    keys("")
    token = encrypt_secrets(SECRETS)  # derived from JWT_SECRET
    keys(Fernet.generate_key().decode())
    assert decrypt_secrets(token) == SECRETS


def test_rotation_keeps_old_secrets_readable_and_encrypts_with_the_first_key(keys):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    keys(old)
    old_token = encrypt_secrets(SECRETS)
    keys(f"{new},{old}")
    assert decrypt_secrets(old_token) == SECRETS
    new_token = encrypt_secrets(SECRETS)
    assert Fernet(new.encode()).decrypt(new_token.encode())


def test_secrets_under_an_unknown_key_are_reported_unreadable(keys):
    keys("", jwt_secret="first-secret")
    token = encrypt_secrets(SECRETS)
    keys("", jwt_secret="rotated-secret")
    with pytest.raises(CredentialsUnreadableError):
        decrypt_secrets(token)


def test_malformed_secrets_are_reported_unreadable(keys):
    keys("")
    token = credentials._fernet().encrypt(b'["not", "a", "dict"]').decode()
    with pytest.raises(CredentialsUnreadableError):
        decrypt_secrets(token)


def test_nothing_is_stored_for_empty_secrets():
    assert encrypt_secrets({}) is None
    assert decrypt_secrets(None) == {}


def test_unreadable_secrets_block_actions_but_not_the_device(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-rotated")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:0F:01")
    # As if they were stored under a key that is no longer configured.
    with Session(engine) as session:
        stored = session.get(Device, uuid.UUID(device["id"]))
        stored.power_secrets_encrypted = (
            Fernet(Fernet.generate_key()).encrypt(b'{"password": "calvin"}').decode()
        )
        session.add(stored)
        session.commit()

    with connected(client, agent["token"], "relay-rotated", plugins=BOTH_PLUGINS):
        response = client.post(f"/api/devices/{device['id']}/power/status", headers=admin_headers)
    assert response.status_code == 422
    assert "enter them again" in response.json()["message"]

    listed = client.get(f"/api/devices/{device['id']}", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["power_secret_fields"] == []

    # Entering the password again makes the device usable.
    updated = client.put(
        f"/api/devices/{device['id']}",
        json={"power_secrets": {"password": "calvin"}},
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["power_secret_fields"] == ["password"]
