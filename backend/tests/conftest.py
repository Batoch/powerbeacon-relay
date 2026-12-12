"""Test fixtures: a throwaway SQLite database and a running app (lifespan included)."""

import os
import tempfile
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

_DB_DIR = tempfile.mkdtemp(prefix="powerbeacon-tests-")
# Settings are read at import time, so configure them before importing the app.
os.environ["DB_URL"] = f"sqlite:///{Path(_DB_DIR) / 'test.db'}"
os.environ["JWT_SECRET"] = "test-secret-key-for-the-test-suite-only"

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from main import app
from powerbeacon.core.db import engine
from powerbeacon.core.security import create_access_token
from powerbeacon.crud import user_crud
from powerbeacon.models import User, UserCreate
from powerbeacon.models.users import UserRole


@pytest.fixture(scope="session")
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def _user_headers(username: str, role: UserRole) -> dict[str, str]:
    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == username)).first()
        if user is None:
            user = user_crud.create_user(
                session=session,
                user_create=UserCreate(username=username, password="password123", role=role),
            )
        token = create_access_token(user.id, timedelta(hours=1))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers(client: TestClient) -> dict[str, str]:
    return _user_headers("admin", UserRole.ADMIN)


@pytest.fixture
def viewer_headers(client: TestClient) -> dict[str, str]:
    return _user_headers("viewer", UserRole.VIEWER)
