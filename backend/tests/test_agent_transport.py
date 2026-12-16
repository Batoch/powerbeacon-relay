"""Enrollment and the outbound agent WebSocket (agent -> backend)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session, select
from starlette.websockets import WebSocketDisconnect

from powerbeacon.core.db import engine
from powerbeacon.models import AgentEnrollmentToken
from tests.helpers import (
    agent_row,
    connected,
    create_device,
    create_enrollment_token,
    enroll,
    eventually,
    new_agent,
    serve_one_request,
)


def test_only_admins_create_enrollment_tokens(client, viewer_headers):
    response = client.post(
        "/api/agents/enrollment-tokens", json={"expires_in_minutes": 30}, headers=viewer_headers
    )
    assert response.status_code == 403


def test_enrollment_token_expiry_is_timezone_aware(client, admin_headers):
    response = client.post(
        "/api/agents/enrollment-tokens", json={"expires_in_minutes": 30}, headers=admin_headers
    )
    expires_at = datetime.fromisoformat(response.json()["expires_at"])
    assert expires_at.tzinfo is not None
    remaining = expires_at - datetime.now(UTC)
    assert timedelta(minutes=29) < remaining <= timedelta(minutes=30)


def test_enrollment_token_is_single_use(client, admin_headers):
    token = create_enrollment_token(client, admin_headers)
    credentials = enroll(client, token, "relay-single-use")
    assert credentials["token"] and credentials["agent_id"]

    reuse = client.post(
        "/api/agents/enroll",
        json={"enrollment_token": token, "hostname": "evil", "os": "linux", "version": "x"},
    )
    assert reuse.status_code == 401


def test_expired_enrollment_token_is_rejected(client, admin_headers):
    token = create_enrollment_token(client, admin_headers)
    with Session(engine) as session:
        row = session.exec(
            select(AgentEnrollmentToken).order_by(AgentEnrollmentToken.created_at.desc())
        ).first()
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        session.add(row)
        session.commit()

    response = client.post(
        "/api/agents/enroll",
        json={"enrollment_token": token, "hostname": "late", "os": "linux", "version": "x"},
    )
    assert response.status_code == 401


def test_clear_agent_token_is_not_stored(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-hash")
    agent = agent_row(credentials["agent_id"])
    assert agent.token_hash != credentials["token"]
    assert len(agent.token_hash) == 64


def test_websocket_rejects_unknown_token(client):
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(
            "/api/agents/ws", headers={"Authorization": "Bearer not-a-real-token"}
        ) as ws,
    ):
        ws.receive_json()


def test_websocket_rejects_missing_hello(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-no-hello")
    with client.websocket_connect(
        "/api/agents/ws", headers={"Authorization": f"Bearer {credentials['token']}"}
    ) as ws:
        ws.send_json({"type": "heartbeat"})
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 4400


def test_connection_drives_status_and_plugins(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-status")
    agent_id = credentials["agent_id"]
    assert agent_row(agent_id).status == "offline"

    with connected(client, credentials["token"], hostname="relay-status-renamed"):
        listed = client.get(f"/api/agents/{agent_id}", headers=admin_headers).json()
        assert listed["status"] == "online"
        assert listed["hostname"] == "relay-status-renamed"
        assert [plugin["name"] for plugin in listed["plugins"]] == ["wol"]
        assert listed["plugins"][0]["actions"] == ["power_on"]
        assert "port" not in listed

    # The server notices the disconnect asynchronously.
    assert eventually(lambda: agent_row(agent_id).status == "offline")


def test_wake_is_sent_down_the_agent_socket(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-wake")
    device_id = create_device(credentials["agent_id"], "AA:BB:CC:DD:EE:01")

    with connected(client, credentials["token"]) as ws:
        thread, seen = serve_one_request(ws, lambda _: {"ok": True, "result": {"sent": True}})
        response = client.post(f"/api/devices/{device_id}/wake", headers=admin_headers)
        thread.join(timeout=5)

    assert response.status_code == 202, response.text
    assert seen["method"] == "power.execute"
    assert seen["params"] == {
        "plugin": "wol",
        "action": "power_on",
        "config": {"mac": "AA:BB:CC:DD:EE:01", "broadcast": "192.168.10.255", "port": 9},
    }


def test_wake_reports_agent_failure(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-wake-fail")
    device_id = create_device(credentials["agent_id"], "AA:BB:CC:DD:EE:02")

    with connected(client, credentials["token"]) as ws:
        thread, _ = serve_one_request(ws, lambda _: {"ok": False, "error": "no such interface"})
        response = client.post(f"/api/devices/{device_id}/wake", headers=admin_headers)
        thread.join(timeout=5)

    assert response.status_code == 503


def test_wake_with_disconnected_agent_reports_it_offline(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-offline")
    device_id = create_device(credentials["agent_id"], "AA:BB:CC:DD:EE:03")

    response = client.post(f"/api/devices/{device_id}/wake", headers=admin_headers)
    assert response.status_code == 503
    assert "relay-offline" in response.json()["message"]


def test_reenrollment_keeps_identity_and_voids_old_token(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-reinstall")
    agent_id = credentials["agent_id"]
    device_id = create_device(agent_id, "AA:BB:CC:DD:EE:04")

    token = create_enrollment_token(client, admin_headers, agent_id=uuid.UUID(agent_id))
    renewed = enroll(client, token, "relay-reinstall")
    assert renewed["agent_id"] == agent_id
    assert renewed["token"] != credentials["token"]

    with pytest.raises(WebSocketDisconnect), connected(client, credentials["token"]):
        pass

    with connected(client, renewed["token"]) as ws:
        thread, _ = serve_one_request(ws, lambda _: {"ok": True, "result": {}})
        response = client.post(f"/api/devices/{device_id}/wake", headers=admin_headers)
        thread.join(timeout=5)
    assert response.status_code == 202


def test_deleting_an_agent_closes_its_socket(client, admin_headers):
    credentials = new_agent(client, admin_headers, "relay-delete")
    with connected(client, credentials["token"]) as ws:
        response = client.delete(f"/api/agents/{credentials['agent_id']}", headers=admin_headers)
        assert response.status_code == 200
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 4401
