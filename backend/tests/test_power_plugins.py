"""Power methods other than Wake-on-LAN: per-device plugin, encrypted secrets, actions."""

import uuid

import pytest
from sqlmodel import Session

from powerbeacon.core.db import engine
from powerbeacon.models import Device
from powerbeacon.services import power_service as power_service_module
from powerbeacon.services.device_reachability_service import device_reachability_service
from tests.helpers import WOL_PLUGIN, connected, create_device, new_agent, serve_one_request

REDFISH_PLUGIN = {
    "name": "redfish",
    "version": "1.0.0",
    "description": "Server power through the BMC's Redfish API",
    "actions": ["power_on", "power_off", "power_off_force", "reboot", "reboot_force", "status"],
    "config_schema": {"type": "object", "required": ["host", "username", "password"]},
}
BOTH_PLUGINS = [REDFISH_PLUGIN, WOL_PLUGIN]


def create_redfish_device(client, headers, agent_ids: list[str], mac: str) -> dict:
    response = client.post(
        "/api/devices",
        json={
            "name": f"server-{mac}",
            "mac_address": mac,
            "ip_address": "10.0.0.20",
            "os_type": "linux",
            "agent_ids": agent_ids,
            "power_plugin": "redfish",
            "power_config": {"host": "10.0.0.5", "username": "root", "tls_skip_verify": True},
            "power_secrets": {"password": "calvin"},
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def stored_device(device_id: str) -> Device:
    with Session(engine) as session:
        device = session.get(Device, uuid.UUID(device_id))
        assert device is not None
        return device


def test_secrets_are_encrypted_and_never_returned(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-secret")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:00:01")

    assert device["power_plugin"] == "redfish"
    assert device["power_config"]["host"] == "10.0.0.5"
    assert device["power_secret_fields"] == ["password"]
    listed = client.get("/api/devices", headers=admin_headers).text
    assert "calvin" not in listed
    assert "calvin" not in client.get(f"/api/devices/{device['id']}", headers=admin_headers).text

    encrypted = stored_device(device["id"]).power_secrets_encrypted
    assert encrypted
    assert "calvin" not in encrypted


def test_power_action_sends_config_and_secrets_to_the_agent(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-bmc")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:00:02")

    with connected(client, agent["token"], "relay-bmc", plugins=BOTH_PLUGINS) as ws:
        thread, seen = serve_one_request(
            ws, lambda _: {"ok": True, "result": {"changed": True, "reset_type": "GracefulRestart"}}
        )
        response = client.post(f"/api/devices/{device['id']}/power/reboot", headers=admin_headers)
        thread.join(timeout=5)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["agents"] == ["relay-bmc"]
    assert body["result"]["reset_type"] == "GracefulRestart"
    assert seen["params"] == {
        "plugin": "redfish",
        "action": "reboot",
        "config": {
            "host": "10.0.0.5",
            "username": "root",
            "tls_skip_verify": True,
            "password": "calvin",
        },
    }


def test_wake_route_uses_the_device_power_plugin(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-bmc-wake")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:00:03")

    with connected(client, agent["token"], plugins=BOTH_PLUGINS) as ws:
        thread, seen = serve_one_request(ws, lambda _: {"ok": True, "result": {"changed": True}})
        response = client.post(f"/api/devices/{device['id']}/wake", headers=admin_headers)
        thread.join(timeout=5)

    assert response.status_code == 202, response.text
    assert seen["params"]["plugin"] == "redfish"
    assert seen["params"]["action"] == "power_on"


def test_viewers_read_status_but_cannot_act(client, admin_headers, viewer_headers):
    agent = new_agent(client, admin_headers, "relay-viewer")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:00:04")

    response = client.post(f"/api/devices/{device['id']}/power/power_off", headers=viewer_headers)
    assert response.status_code == 403

    with connected(client, agent["token"], plugins=BOTH_PLUGINS) as ws:
        thread, _ = serve_one_request(ws, lambda _: {"ok": True, "result": {"power_state": "On"}})
        response = client.post(f"/api/devices/{device['id']}/power/status", headers=viewer_headers)
        thread.join(timeout=5)
    assert response.status_code == 200, response.text
    assert response.json()["result"] == {"power_state": "On"}


def test_agent_without_the_plugin_is_not_used(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-old")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:00:05")

    # The agent announces only Wake-on-LAN.
    with connected(client, agent["token"], plugins=[WOL_PLUGIN]):
        response = client.post(f"/api/devices/{device['id']}/power/status", headers=admin_headers)
    assert response.status_code == 422
    assert "redfish" in response.json()["message"]


def test_wake_on_lan_devices_only_power_on(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-wol-only")
    device_id = create_device(agent["agent_id"], "AA:BB:CC:00:00:06")
    response = client.post(f"/api/devices/{device_id}/power/power_off", headers=admin_headers)
    assert response.status_code == 422


def test_next_agent_is_tried_when_one_fails(client, admin_headers):
    first = new_agent(client, admin_headers, "relay-a")
    second = new_agent(client, admin_headers, "relay-b")
    device = create_redfish_device(
        client, admin_headers, [first["agent_id"], second["agent_id"]], "AA:BB:CC:00:00:07"
    )

    with (
        connected(client, first["token"], "relay-a", plugins=BOTH_PLUGINS) as ws_a,
        connected(client, second["token"], "relay-b", plugins=BOTH_PLUGINS) as ws_b,
    ):
        thread_a, seen_a = serve_one_request(
            ws_a, lambda _: {"ok": False, "error": "GET /redfish/v1/Systems: i/o timeout"}
        )
        thread_b, seen_b = serve_one_request(ws_b, lambda _: {"ok": True, "result": {}})
        response = client.post(f"/api/devices/{device['id']}/power/power_on", headers=admin_headers)
        thread_a.join(timeout=5)
        thread_b.join(timeout=5)

    assert response.status_code == 200, response.text
    assert seen_a["params"]["action"] == "power_on"
    assert seen_b["params"]["action"] == "power_on"
    assert response.json()["agents"] == ["relay-b"]


def test_a_timed_out_command_is_not_sent_again(client, admin_headers, monkeypatch):
    monkeypatch.setattr(power_service_module, "PLUGIN_ACTION_TIMEOUT_SEC", 0.3)
    first = new_agent(client, admin_headers, "relay-slow-a")
    second = new_agent(client, admin_headers, "relay-slow-b")
    device = create_redfish_device(
        client, admin_headers, [first["agent_id"], second["agent_id"]], "AA:BB:CC:00:00:08"
    )

    with (
        connected(client, first["token"], "relay-slow-a", plugins=BOTH_PLUGINS),
        connected(client, second["token"], "relay-slow-b", plugins=BOTH_PLUGINS),
    ):
        # Neither agent answers: the first times out and the second is not asked.
        response = client.post(
            f"/api/devices/{device['id']}/power/power_off", headers=admin_headers
        )

    assert response.status_code == 503
    message = response.json()["message"]
    assert "relay-slow-a: timed out" in message
    assert "relay-slow-b" not in message


@pytest.mark.parametrize("change", ["keep", "switch_to_wol"])
def test_updating_a_device_keeps_or_drops_its_secrets(client, admin_headers, change):
    agent = new_agent(client, admin_headers, f"relay-update-{change}")
    mac = "AA:BB:CC:00:00:09" if change == "keep" else "AA:BB:CC:00:00:0A"
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], mac)

    body = {"name": "renamed"} if change == "keep" else {"power_plugin": "wol"}
    response = client.put(f"/api/devices/{device['id']}", json=body, headers=admin_headers)
    assert response.status_code == 200, response.text
    updated = response.json()

    if change == "keep":
        assert updated["power_secret_fields"] == ["password"]
        assert updated["power_config"]["host"] == "10.0.0.5"
    else:
        assert updated["power_secret_fields"] == []
        assert updated["power_config"] == {}
        assert stored_device(device["id"]).power_secrets_encrypted is None


@pytest.mark.parametrize(
    "config_change",
    [{"host": "10.6.6.6"}, {"tls_skip_verify": False}, {"system_id": "System.Embedded.1"}],
)
def test_changing_the_power_settings_needs_the_secrets_again(client, admin_headers, config_change):
    agent = new_agent(client, admin_headers, f"relay-retarget-{len(str(config_change))}")
    mac = f"AA:BB:CC:00:01:{len(str(config_change)):02X}"
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], mac)
    stored_token = stored_device(device["id"]).power_secrets_encrypted
    config = {**device["power_config"], **config_change}

    refused = client.put(
        f"/api/devices/{device['id']}", json={"power_config": config}, headers=admin_headers
    )
    assert refused.status_code == 422
    assert "secrets" in refused.json()["message"]
    assert stored_device(device["id"]).power_secrets_encrypted == stored_token
    assert stored_device(device["id"]).power_config == device["power_config"]

    accepted = client.put(
        f"/api/devices/{device['id']}",
        json={"power_config": config, "power_secrets": {"password": "calvin"}},
        headers=admin_headers,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["power_config"] == config
    assert accepted.json()["power_secret_fields"] == ["password"]


def test_sending_the_same_power_settings_keeps_the_secrets(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-same-settings")
    device = create_redfish_device(client, admin_headers, [agent["agent_id"]], "AA:BB:CC:00:02:01")

    response = client.put(
        f"/api/devices/{device['id']}",
        json={"name": "renamed", "power_config": dict(device["power_config"])},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["power_secret_fields"] == ["password"]


def test_wake_on_lan_takes_no_secrets(client, admin_headers):
    response = client.post(
        "/api/devices",
        json={
            "name": "pc",
            "mac_address": "AA:BB:CC:00:00:0B",
            "os_type": "linux",
            "power_secrets": {"password": "x"},
        },
        headers=admin_headers,
    )
    assert response.status_code == 422


def device_payload(mac: str | None, **extra) -> dict:
    return {
        "name": f"device-{mac or uuid.uuid4().hex[:6]}",
        "mac_address": mac,
        "ip_address": "10.0.0.20",
        "os_type": "linux",
        **extra,
    }


REDFISH_SETTINGS = {
    "power_plugin": "redfish",
    "power_config": {"host": "10.0.0.5", "username": "root"},
    "power_secrets": {"password": "calvin"},
}


def test_mac_is_only_required_for_wake_on_lan(client, admin_headers):
    response = client.post("/api/devices", json=device_payload(None), headers=admin_headers)
    assert response.status_code == 422
    assert "MAC" in response.json()["message"]

    # Two devices without a MAC do not clash on the unique index.
    for _ in range(2):
        response = client.post(
            "/api/devices", json=device_payload("", **REDFISH_SETTINGS), headers=admin_headers
        )
        assert response.status_code == 201, response.text
        assert response.json()["mac_address"] is None
    device_id = response.json()["id"]

    response = client.put(
        f"/api/devices/{device_id}", json={"power_plugin": "wol"}, headers=admin_headers
    )
    assert response.status_code == 422


def test_wake_on_lan_cannot_use_the_power_state_check(client, admin_headers):
    response = client.post(
        "/api/devices",
        json=device_payload("AA:BB:CC:00:01:01", online_check="power_state"),
        headers=admin_headers,
    )
    assert response.status_code == 422

    response = client.post(
        "/api/devices",
        json=device_payload("AA:BB:CC:00:01:02", online_check="power_state", **REDFISH_SETTINGS),
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    device = response.json()
    assert device["online_check"] == "power_state"

    # Switching back to Wake-on-LAN falls back to the ping check.
    response = client.put(
        f"/api/devices/{device['id']}", json={"power_plugin": "wol"}, headers=admin_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["online_check"] == "ping"


def run_poll(ws, reply) -> dict:
    """Run one reachability poll while the fake agent answers its request."""
    thread, seen = serve_one_request(ws, reply)
    device_reachability_service.poll_once()
    thread.join(timeout=5)
    return seen


@pytest.mark.parametrize("power_state", ["On", "Off"])
def test_poller_takes_online_status_from_the_power_state(client, admin_headers, power_state):
    agent = new_agent(client, admin_headers, f"relay-poll-{power_state}")
    response = client.post(
        "/api/devices",
        json=device_payload(
            None, online_check="power_state", agent_ids=[agent["agent_id"]], **REDFISH_SETTINGS
        ),
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    device_id = response.json()["id"]

    with connected(client, agent["token"], f"relay-poll-{power_state}", plugins=BOTH_PLUGINS) as ws:
        seen = run_poll(ws, lambda _: {"ok": True, "result": {"power_state": power_state}})

    assert seen["method"] == "power.execute"
    assert seen["params"]["action"] == "status"
    assert seen["params"]["config"]["password"] == "calvin"
    device = stored_device(device_id)
    assert device.is_online is (power_state == "On")
    assert device.last_reachability_check_at is not None


def test_status_action_refreshes_the_online_badge(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-badge")
    response = client.post(
        "/api/devices",
        json=device_payload(
            None, online_check="power_state", agent_ids=[agent["agent_id"]], **REDFISH_SETTINGS
        ),
        headers=admin_headers,
    )
    device_id = response.json()["id"]
    assert stored_device(device_id).is_online is False

    with connected(client, agent["token"], "relay-badge", plugins=BOTH_PLUGINS) as ws:
        thread, _ = serve_one_request(ws, lambda _: {"ok": True, "result": {"power_state": "On"}})
        response = client.post(f"/api/devices/{device_id}/power/status", headers=admin_headers)
        thread.join(timeout=5)
    assert response.status_code == 200, response.text
    assert stored_device(device_id).is_online is True


def test_ping_check_without_mac_probes_the_ip(client, admin_headers):
    agent = new_agent(client, admin_headers, "relay-ping-ip")
    response = client.post(
        "/api/devices",
        json=device_payload(None, agent_ids=[agent["agent_id"]], **REDFISH_SETTINGS),
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text

    with connected(client, agent["token"], "relay-ping-ip", plugins=BOTH_PLUGINS) as ws:
        seen = run_poll(ws, lambda _: {"ok": True, "result": {"online": True}})

    assert seen["method"] == "reachability.probe"
    assert seen["params"] == {"ip": "10.0.0.20"}
