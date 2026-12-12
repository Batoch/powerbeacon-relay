"""CRUD operations for Agent model."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, select

from powerbeacon.core.security import generate_secret_token, hash_token
from powerbeacon.models.agents import (
    Agent,
    AgentEnrollmentRequest,
    AgentEnrollmentToken,
    AgentStatus,
)


def _as_utc(value: datetime) -> datetime:
    # SQLite drops tzinfo; treat naive values as UTC.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def create_enrollment_token(
    *,
    session: Session,
    created_by_id: uuid.UUID | None,
    expires_in_minutes: int,
    agent_id: uuid.UUID | None = None,
) -> tuple[AgentEnrollmentToken, str]:
    """Create a one-time enrollment token. Returns the row and the clear token.

    With agent_id, the token re-enrolls that existing agent instead of creating one.
    """
    token = generate_secret_token()
    db_obj = AgentEnrollmentToken(
        token_hash=hash_token(token),
        created_by_id=created_by_id,
        expires_at=datetime.now(UTC) + timedelta(minutes=expires_in_minutes),
        agent_id=agent_id,
    )
    session.add(db_obj)
    session.commit()
    session.refresh(db_obj)
    return db_obj, token


def enroll_agent(
    *, session: Session, enrollment: AgentEnrollmentRequest, remote_ip: str
) -> tuple[Agent, str] | None:
    """Consume an enrollment token and create (or re-enroll) an agent.

    Returns (agent, clear agent token), or None if the enrollment token is unknown,
    expired or already used. The token is consumed in the same transaction as the
    agent creation, so it can only ever enroll one agent. A token created for an
    existing agent replaces that agent's credentials, so the old ones stop working.
    """
    now = datetime.now(UTC)
    statement = select(AgentEnrollmentToken).where(
        AgentEnrollmentToken.token_hash == hash_token(enrollment.enrollment_token)
    )
    enrollment_token = session.exec(statement).first()
    if (
        enrollment_token is None
        or enrollment_token.used_at is not None
        or _as_utc(enrollment_token.expires_at) <= now
    ):
        return None

    token = generate_secret_token()
    agent = None
    if enrollment_token.agent_id is not None:
        agent = get_agent_by_id(session=session, agent_id=enrollment_token.agent_id)
    if agent is None:
        agent = Agent(
            hostname=enrollment.hostname,
            ip=remote_ip[:45],
            os=enrollment.os,
            version=enrollment.version,
            token_hash=hash_token(token),
            status=AgentStatus.OFFLINE,
            last_seen=now,
        )
    else:
        agent.hostname = enrollment.hostname
        agent.ip = remote_ip[:45]
        agent.os = enrollment.os
        agent.version = enrollment.version
        agent.token_hash = hash_token(token)
        agent.status = AgentStatus.OFFLINE
    session.add(agent)
    session.flush()

    enrollment_token.used_at = now
    enrollment_token.agent_id = agent.id
    session.add(enrollment_token)
    session.commit()
    session.refresh(agent)
    return agent, token


def get_agent_by_id(*, session: Session, agent_id: uuid.UUID) -> Agent | None:
    """Get agent by ID."""
    statement = select(Agent).where(Agent.id == agent_id)
    return session.exec(statement).first()


def get_agent_by_token(*, session: Session, token: str) -> Agent | None:
    """Get agent by its clear authentication token."""
    statement = select(Agent).where(Agent.token_hash == hash_token(token))
    return session.exec(statement).first()


def get_agents(*, session: Session, skip: int = 0, limit: int = 100) -> list[Agent]:
    """Get all agents with pagination."""
    statement = select(Agent).offset(skip).limit(limit)
    return list(session.exec(statement).all())


def update_agent_status(*, session: Session, agent: Agent, status: AgentStatus) -> Agent:
    """Update agent's status."""
    agent.status = status
    session.add(agent)
    session.commit()
    session.refresh(agent)
    return agent


def mark_all_agents_offline(*, session: Session) -> None:
    """Reset every agent to offline, e.g. at startup when no connection exists yet."""
    statement = select(Agent).where(Agent.status == AgentStatus.ONLINE)
    agents = list(session.exec(statement).all())
    for agent in agents:
        agent.status = AgentStatus.OFFLINE
        session.add(agent)
    if agents:
        session.commit()


def delete_agent(*, session: Session, agent_id: uuid.UUID) -> bool:
    """Delete an agent by ID."""
    agent = get_agent_by_id(session=session, agent_id=agent_id)
    if not agent:
        return False
    agent.devices = []
    statement = select(AgentEnrollmentToken).where(AgentEnrollmentToken.agent_id == agent_id)
    for enrollment_token in session.exec(statement).all():
        if enrollment_token.used_at is None:
            # A pending re-enrollment token for this agent must not outlive it.
            session.delete(enrollment_token)
        else:
            enrollment_token.agent_id = None
            session.add(enrollment_token)
    session.delete(agent)
    session.commit()
    return True


def get_online_agents(*, session: Session) -> list[Agent]:
    """Get all online agents."""
    statement = select(Agent).where(Agent.status == AgentStatus.ONLINE)
    return list(session.exec(statement).all())
