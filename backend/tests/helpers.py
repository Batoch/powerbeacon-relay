"""Helpers shared by the tests: enroll agents and play an agent on the WebSocket."""

import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from powerbeacon.core.db import engine
from powerbeacon.models import Agent, Device, User
from powerbeacon.models.devices import OSType

WOL_PLUGIN = {
    "name": "wol",
    "version": "1.0.0",
    "description": "Wake-on-LAN magic packet",
    "actions": ["power_on"],
    "config_schema": {"type": "object", "required": ["mac"]},
}


def create_enrollment_token(
    client: TestClient, headers: dict[str, str], agent_id: uuid.UUID | None = None
) -> str:
    body: dict[str, Any] = {"expires_in_minutes": 30}
    if agent_id is not None:
        body["agent_id"] = str(agent_id)
    response = client.post("/api/agents/enrollment-tokens", json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["token"]


def enroll(client: TestClient, enrollment_token: str, hostname: str = "relay") -> dict:
    response = client.post(
        "/api/agents/enroll",
        json={
            "enrollment_token": enrollment_token,
            "hostname": hostname,
            "os": "linux",
            "version": "2.0.0",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def new_agent(client: TestClient, headers: dict[str, str], hostname: str) -> dict:
    return enroll(client, create_enrollment_token(client, headers), hostname)


@contextmanager
def connected(
    client: TestClient, token: str, hostname: str = "relay", plugins: list[dict] | None = None
):
    with client.websocket_connect(
        "/api/agents/ws", headers={"Authorization": f"Bearer {token}"}
    ) as ws:
        ws.send_json(
            {
                "type": "hello",
                "hostname": hostname,
                "os": "linux",
                "version": "2.0.0",
                "plugins": [WOL_PLUGIN] if plugins is None else plugins,
            }
        )
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome"
        yield ws


def serve_one_request(ws, reply) -> tuple[threading.Thread, dict]:
    """Answer the next backend request on ws from a thread, like a real agent."""
    seen: dict = {}

    def run() -> None:
        request = ws.receive_json()
        seen.update(request)
        ws.send_json({"type": "response", "id": request["id"], **reply(request)})

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, seen


def eventually(condition, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def agent_row(agent_id: str) -> Agent | None:
    with Session(engine) as session:
        return session.get(Agent, uuid.UUID(agent_id))


def create_device(agent_id: str, mac: str, ip: str = "192.168.10.42") -> uuid.UUID:
    with Session(engine) as session:
        admin = session.exec(select(User).where(User.username == "admin")).one()
        agent = session.get(Agent, uuid.UUID(agent_id))
        device = Device(
            name=f"pc-{mac}",
            mac_address=mac,
            ip_address=ip,
            os_type=OSType.LINUX,
            owner_id=admin.id,
            agents=[agent],
        )
        session.add(device)
        session.commit()
        return device.id
