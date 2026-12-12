import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import JSON, Column, DateTime
from sqlmodel import Field, Relationship, SQLModel

from powerbeacon.models.links import DeviceAgentLink

if TYPE_CHECKING:
    from powerbeacon.models.clusters import Cluster
    from powerbeacon.models.devices import Device


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


class AgentOS(str, Enum):
    LINUX = "linux"
    WINDOWS = "windows"
    DARWIN = "darwin"


class AgentStatus(str, Enum):
    ONLINE = "online"
    OFFLINE = "offline"


class AgentPluginInfo(SQLModel):
    """A power plugin announced by an agent in its hello message."""

    name: str
    version: str = ""
    description: str = ""
    actions: list[str] = Field(default_factory=list)
    config_schema: dict[str, Any] | None = None


class AgentBase(SQLModel):
    hostname: str
    # Remote address the agent last connected from (informational only: the
    # backend never opens connections to agents).
    ip: str = Field(default="", max_length=45, index=True)
    os: AgentOS
    version: str
    cluster_id: uuid.UUID | None = Field(default=None, foreign_key="clusters.id", index=True)


class AgentEnrollmentRequest(SQLModel):
    """Sent once by a new agent to exchange a one-time enrollment token for credentials."""

    enrollment_token: str = Field(min_length=16, max_length=256)
    hostname: str = Field(min_length=1, max_length=255)
    os: AgentOS
    version: str = Field(max_length=64)


class AgentEnrollmentResponse(SQLModel):
    agent_id: str
    token: str


class Agent(AgentBase, table=True):
    """Agent database model"""

    __tablename__ = "agents"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    # SHA-256 of the agent's secret token. The clear token only lives on the agent.
    token_hash: str = Field(index=True, unique=True, max_length=64)
    status: AgentStatus = Field(default=AgentStatus.OFFLINE)
    plugins: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))
    last_seen: datetime = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),
    )
    created_at: datetime = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),
    )
    cluster: Optional["Cluster"] = Relationship(back_populates="agents")
    devices: list["Device"] = Relationship(
        back_populates="agents",
        link_model=DeviceAgentLink,
    )


class AgentPublic(AgentBase):
    """Public agent response model"""

    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    owner_name: str | None = None
    status: AgentStatus
    last_seen: datetime
    created_at: datetime
    cluster_name: str | None = None
    device_count: int = 0
    plugins: list[AgentPluginInfo] = Field(default_factory=list)


class AgentsPublic(SQLModel):
    """List of public agents"""

    agents: list[AgentPublic]
    count: int


class AgentEnrollmentToken(SQLModel, table=True):
    """One-time token an administrator hands to a new agent."""

    __tablename__ = "agent_enrollment_tokens"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    token_hash: str = Field(index=True, unique=True, max_length=64)
    created_by_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(
        default_factory=get_datetime_utc,
        sa_type=DateTime(timezone=True),
    )
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    used_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    # Set at creation to re-enroll an existing agent (new credentials, same identity,
    # cluster and devices); otherwise set on use to the newly created agent.
    agent_id: uuid.UUID | None = Field(default=None, foreign_key="agents.id", ondelete="SET NULL")


class AgentEnrollmentTokenCreate(SQLModel):
    expires_in_minutes: int = Field(default=60, ge=5, le=60 * 24 * 7)
    agent_id: uuid.UUID | None = None


class AgentEnrollmentTokenCreated(SQLModel):
    """Returned once, on creation: the clear token is never stored."""

    id: uuid.UUID
    token: str
    expires_at: datetime
    agent_id: uuid.UUID | None = None
