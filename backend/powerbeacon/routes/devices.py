import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy.orm import selectinload
from sqlmodel import func, select

from powerbeacon.core.credentials import CredentialsUnreadableError, encrypt_secrets
from powerbeacon.core.deps import CurrentUser, SessionDep
from powerbeacon.models.agents import Agent
from powerbeacon.models.clusters import Cluster
from powerbeacon.models.devices import (
    DEFAULT_POWER_PLUGIN,
    Device,
    DeviceCreate,
    DevicePublic,
    DevicesPublic,
    DeviceUpdate,
    OnlineCheck,
    PowerAction,
    PowerActionResult,
)
from powerbeacon.models.generic import Message
from powerbeacon.services.inventory_service import can_manage_owned_resource, serialize_device
from powerbeacon.services.power_service import (
    DevicePowerResult,
    NoCapableAgentError,
    PowerActionNotSupportedError,
    is_powered_on,
    power_service,
)

router = APIRouter(prefix="/devices", tags=["Devices"])


def _get_device(session: SessionDep, device_id: uuid.UUID) -> Device | None:
    statement = (
        select(Device)
        .where(Device.id == device_id)
        .options(
            selectinload(Device.owner),
            selectinload(Device.cluster),
            selectinload(Device.agents),
        )
    )
    return session.exec(statement).first()


def _get_cluster(session: SessionDep, cluster_id: uuid.UUID | None) -> Cluster | None:
    if not cluster_id:
        return None

    cluster = session.get(Cluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Cluster not found")
    return cluster


def _get_agents(session: SessionDep, agent_ids: list[uuid.UUID]) -> list[Agent]:
    if not agent_ids:
        return []

    statement = select(Agent).where(Agent.id.in_(agent_ids))
    agents = list(session.exec(statement).all())
    if len(agents) != len(set(agent_ids)):
        raise HTTPException(status_code=404, detail="One or more agents were not found")
    return agents


def _validate_agent_cluster_alignment(cluster_id: uuid.UUID | None, agents: list[Agent]) -> None:
    invalid_agents = [agent.hostname for agent in agents if agent.cluster_id != cluster_id]
    if invalid_agents:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Selected agents must belong to the same cluster as the device. "
                f"Invalid agents: {', '.join(sorted(invalid_agents))}."
            ),
        )


def _check_power_settings(plugin: str, mac_address: str | None, online_check: OnlineCheck) -> None:
    if plugin == DEFAULT_POWER_PLUGIN and not mac_address:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Wake-on-LAN needs the device's MAC address.",
        )
    if plugin == DEFAULT_POWER_PLUGIN and online_check == OnlineCheck.POWER_STATE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Wake-on-LAN cannot report a power state: use the ping check.",
        )


def _check_power_secrets(plugin: str, secrets: dict[str, str] | None) -> None:
    if plugin == DEFAULT_POWER_PLUGIN and secrets:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The Wake-on-LAN power method takes no secrets.",
        )


def _build_wake_message(
    device: Device, successful: list[str], failed: list[str], offline: list[str]
) -> str:
    parts = [
        f"Wake request for '{device.name}' dispatched through {len(successful)} agent(s).",
    ]
    if failed:
        parts.append(f"Failed: {', '.join(sorted(failed))}.")
    if offline:
        parts.append(f"Offline: {', '.join(sorted(offline))}.")
    return " ".join(parts)


@router.get("")
async def list_devices(
    current_user: CurrentUser,
    session: SessionDep,
    skip: int = 0,
    limit: int = 100,
):
    count_stmt = select(func.count()).select_from(Device)
    count = session.exec(count_stmt).one()
    statement = (
        select(Device)
        .options(
            selectinload(Device.owner),
            selectinload(Device.cluster),
            selectinload(Device.agents),
        )
        .order_by(Device.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    devices = list(session.exec(statement).all())
    return DevicesPublic(devices=[serialize_device(device) for device in devices], count=count)


@router.get("/{device_id}", response_model=DevicePublic)
async def get_device(
    device_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
):
    device = _get_device(session, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    return serialize_device(device)


@router.post("", response_model=DevicePublic, status_code=status.HTTP_201_CREATED)
async def create_device(
    device_in: DeviceCreate,
    current_user: CurrentUser,
    session: SessionDep,
):
    if current_user.role == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot create devices")

    cluster = _get_cluster(session, device_in.cluster_id)
    if cluster and not can_manage_owned_resource(current_user, cluster.owner_id):
        raise HTTPException(status_code=403, detail="Not authorized to use this cluster")

    agents = _get_agents(session, device_in.agent_ids)
    _validate_agent_cluster_alignment(device_in.cluster_id, agents)

    device_in.mac_address = device_in.mac_address or None
    _check_power_settings(device_in.power_plugin, device_in.mac_address, device_in.online_check)
    _check_power_secrets(device_in.power_plugin, device_in.power_secrets)
    device_data = device_in.model_dump(exclude={"agent_ids", "power_secrets"})
    device = Device.model_validate(
        {
            **device_data,
            "owner_id": current_user.id,
            "power_secrets_encrypted": encrypt_secrets(device_in.power_secrets or {}),
        },
    )
    session.add(device)
    device.agents = agents
    session.commit()
    device = _get_device(session, device.id)
    assert device is not None
    return serialize_device(device)


@router.put("/{device_id}", response_model=DevicePublic)
async def update_device(
    device_id: uuid.UUID,
    device_in: DeviceUpdate,
    current_user: CurrentUser,
    session: SessionDep,
):
    device = _get_device(session, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    if not can_manage_owned_resource(current_user, device.owner_id):
        raise HTTPException(status_code=403, detail="Not authorized to update this device")

    device_data = device_in.model_dump(exclude_unset=True)
    next_cluster_id = device_data.get("cluster_id", device.cluster_id)
    cluster = _get_cluster(session, next_cluster_id)
    if cluster and not can_manage_owned_resource(current_user, cluster.owner_id):
        raise HTTPException(status_code=403, detail="Not authorized to use this cluster")

    agent_ids = device_data.pop("agent_ids", [agent.id for agent in device.agents])
    agents = _get_agents(session, agent_ids)
    _validate_agent_cluster_alignment(next_cluster_id, agents)

    if device_data.get("power_plugin") is None:
        device_data.pop("power_plugin", None)
    if "power_config" in device_data and device_data["power_config"] is None:
        device_data["power_config"] = {}
    if device_data.get("online_check") is None:
        device_data.pop("online_check", None)
    if "mac_address" in device_data:
        device_data["mac_address"] = device_data["mac_address"] or None
    next_plugin = device_data.get("power_plugin", device.power_plugin)
    if next_plugin == DEFAULT_POWER_PLUGIN and "online_check" not in device_data:
        # Wake-on-LAN cannot report a power state.
        device_data["online_check"] = OnlineCheck.PING
    _check_power_settings(
        next_plugin,
        device_data.get("mac_address", device.mac_address),
        device_data.get("online_check", device.online_check),
    )
    config_changed = "power_config" in device_data and device_data["power_config"] != (
        device.power_config or {}
    )
    if (
        "power_secrets" not in device_data
        and next_plugin == device.power_plugin
        and config_changed
        and device.power_secrets_encrypted
    ):
        # The stored secrets (a BMC password...) must not follow the device to
        # a new target, e.g. another host or a disabled certificate check,
        # unless the person who changes it knows them.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The power method's settings changed: enter its secrets "
            "(such as the BMC password) again.",
        )
    if "power_secrets" in device_data:
        secrets = device_data.pop("power_secrets") or {}
        _check_power_secrets(next_plugin, secrets)
        device.power_secrets_encrypted = encrypt_secrets(secrets)
    elif next_plugin != device.power_plugin:
        # Secrets belong to the previous power method.
        device.power_secrets_encrypted = None
    if next_plugin != device.power_plugin and "power_config" not in device_data:
        device_data["power_config"] = {}

    device.sqlmodel_update(device_data)
    device.updated_at = datetime.now(UTC)
    device.agents = agents
    session.add(device)
    session.commit()
    device = _get_device(session, device.id)
    assert device is not None
    return serialize_device(device)


@router.delete("/{device_id}")
async def delete_device(
    device_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
):
    device = _get_device(session, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    if not can_manage_owned_resource(current_user, device.owner_id):
        raise HTTPException(status_code=403, detail="Not authorized to delete this device")

    device.agents = []
    session.delete(device)
    session.commit()
    return Message(message="Device deleted successfully")


@router.post("/{device_id}/wake", status_code=status.HTTP_202_ACCEPTED)
async def wake_device(
    device_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
):
    device = _get_device(session, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    if current_user.role == "viewer":
        raise HTTPException(status_code=403, detail="Viewers cannot perform device actions")
    if not can_manage_owned_resource(current_user, device.owner_id):
        raise HTTPException(status_code=403, detail="Not authorized to wake this device")

    result = await _run_power_action(device, PowerAction.POWER_ON)
    if result.result and result.result.get("changed") is False:
        return Message(message=f"'{device.name}' is already powered on.")
    return Message(
        message=_build_wake_message(
            device,
            result.successful_agents,
            result.failed_agents,
            result.offline_agents,
        )
    )


async def _run_power_action(device: Device, action: PowerAction) -> DevicePowerResult:
    """Run the action, turning every way it can fail into an HTTP error."""
    if not device.agents:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Device has no associated agents. Associate at least one agent before sending a power action.",
        )
    try:
        result = await power_service.run(device, action)
    except (PowerActionNotSupportedError, NoCapableAgentError, CredentialsUnreadableError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    if not result.successful_agents:
        details = [f"{host}: {error}" for host, error in sorted(result.errors.items())]
        failed_without_error = sorted(set(result.failed_agents) - set(result.errors))
        if failed_without_error:
            details.append(f"Failed: {', '.join(failed_without_error)}")
        if result.offline_agents:
            details.append(f"Offline agents: {', '.join(sorted(result.offline_agents))}")
        what = (
            "dispatch Wake-on-LAN packet"
            if device.power_plugin == DEFAULT_POWER_PLUGIN
            else f"run '{action.value}' with the '{device.power_plugin}' plugin"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to {what} through any associated agent. " + ". ".join(details),
        )
    return result


@router.post("/{device_id}/power/{action}", response_model=PowerActionResult)
async def run_power_action(
    device_id: uuid.UUID,
    action: PowerAction,
    current_user: CurrentUser,
    session: SessionDep,
):
    """Run a power action (power on/off, reboot, status) with the device's power plugin."""
    device = _get_device(session, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    # Reading the power state changes nothing: every user who can see the device may.
    if action != PowerAction.STATUS:
        if current_user.role == "viewer":
            raise HTTPException(status_code=403, detail="Viewers cannot perform device actions")
        if not can_manage_owned_resource(current_user, device.owner_id):
            raise HTTPException(status_code=403, detail="Not authorized to control this device")

    result = await _run_power_action(device, action)
    if action == PowerAction.STATUS and device.online_check == OnlineCheck.POWER_STATE:
        # A fresh power state: show it now rather than at the next poll.
        now = datetime.now(UTC)
        device.is_online = is_powered_on(result.result)
        device.last_reachability_check_at = now
        if device.is_online:
            device.last_online_at = now
        session.add(device)
        session.commit()
    via = ", ".join(sorted(result.successful_agents))
    return PowerActionResult(
        message=f"'{action.value}' for '{device.name}' done through {via}.",
        action=action,
        plugin=device.power_plugin,
        agents=result.successful_agents,
        result=result.result,
    )
