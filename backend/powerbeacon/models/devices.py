import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import JSON, Column, DateTime, String, Text
from sqlmodel import Field, Relationship, SQLModel

from powerbeacon.models.links import DeviceAgentLink

if TYPE_CHECKING:
    from powerbeacon.models.agents import Agent
    from powerbeacon.models.clusters import Cluster
    from powerbeacon.models.users import User


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


# Plugin used when a device has no other power method: Wake-on-LAN through its
# agents, configured from the device's MAC and IP addresses.
DEFAULT_POWER_PLUGIN = "wol"
PLUGIN_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class PowerAction(str, Enum):
    POWER_ON = "power_on"
    POWER_OFF = "power_off"
    POWER_OFF_FORCE = "power_off_force"
    REBOOT = "reboot"
    REBOOT_FORCE = "reboot_force"
    STATUS = "status"


class OnlineCheck(str, Enum):
    """Where the device's online/offline status comes from."""

    # The agents ping the device (and find it by MAC in their neighbour table).
    PING = "ping"
    # The power plugin's "status" action: online when the power state is "On".
    POWER_STATE = "power_state"


class OSType(str, Enum):
    LINUX = "linux"
    WINDOWS = "windows"
    MACOS = "macos"


class DeviceBase(SQLModel):
    name: str
    # Needed by Wake-on-LAN; optional for other power methods.
    mac_address: str | None = Field(default=None, unique=True, index=True)
    ip_address: str | None = Field(default=None, max_length=45, index=True)
    os_type: OSType
    is_active: bool = True
    is_online: bool = False
    last_reachability_check_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    last_online_at: datetime | None = Field(
        default=None,
        sa_type=DateTime(timezone=True),
    )
    description: str | None = None
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    cluster_id: uuid.UUID | None = Field(default=None, foreign_key="clusters.id", index=True)
    # Agent plugin that drives the device's power, and its non-secret settings
    # (e.g. the BMC address for "redfish"). Secrets are stored apart, encrypted.
    power_plugin: str = Field(
        default=DEFAULT_POWER_PLUGIN, max_length=64, regex=PLUGIN_NAME_PATTERN
    )
    power_config: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    online_check: OnlineCheck = Field(
        default=OnlineCheck.PING, sa_type=String(length=16), max_length=16
    )


class DeviceCreate(DeviceBase):
    agent_ids: list[uuid.UUID] = Field(default_factory=list)
    # Write-only secrets for the power plugin (e.g. {"password": "..."}).
    power_secrets: dict[str, str] | None = None


class DeviceUpdate(SQLModel):
    name: str | None = None
    mac_address: str | None = None
    ip_address: str | None = None
    os_type: OSType | None = None
    is_active: bool | None = None
    description: str | None = None
    tags: list[str] | None = None
    cluster_id: uuid.UUID | None = None
    agent_ids: list[uuid.UUID] | None = None
    power_plugin: str | None = Field(default=None, max_length=64, regex=PLUGIN_NAME_PATTERN)
    power_config: dict[str, Any] | None = None
    online_check: OnlineCheck | None = None
    # Omitted: keep the stored secrets (they are dropped if power_plugin changes).
    # Given: replace them; {} clears them.
    power_secrets: dict[str, str] | None = None


class Device(DeviceBase, table=True):
    __tablename__ = "devices"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    owner_id: uuid.UUID | None = Field(default=None, foreign_key="users.id", index=True)
    # Fernet token of the JSON power secrets (see powerbeacon.core.credentials).
    power_secrets_encrypted: str | None = Field(default=None, sa_column=Column(Text))
    created_at: datetime | None = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),
    )
    updated_at: datetime | None = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),
    )
    owner: Optional["User"] = Relationship(back_populates="devices")
    cluster: Optional["Cluster"] = Relationship(back_populates="devices")
    agents: list["Agent"] = Relationship(
        back_populates="devices",
        link_model=DeviceAgentLink,
    )


class DeviceAgentPublic(SQLModel):
    id: uuid.UUID
    hostname: str
    ip: str
    status: str


class DevicePublic(DeviceBase):
    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    owner_name: str | None = None
    cluster_name: str | None = None
    agents: list[DeviceAgentPublic] = Field(default_factory=list)
    # Names of the stored power secrets; their values are never returned.
    power_secret_fields: list[str] = Field(default_factory=list)


class DevicesPublic(SQLModel):
    devices: list[DevicePublic]
    count: int


class PowerActionResult(SQLModel):
    message: str
    action: PowerAction
    plugin: str
    agents: list[str] = Field(default_factory=list)
    # What the plugin returned, e.g. {"power_state": "On"} for status.
    result: dict[str, Any] | None = None
