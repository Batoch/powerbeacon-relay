"""Agent management API routes."""

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError
from sqlalchemy.orm import selectinload
from sqlmodel import Session, func, select

from powerbeacon.core.db import engine
from powerbeacon.core.deps import CurrentUser, SessionDep
from powerbeacon.crud import agent_crud
from powerbeacon.models.agents import (
    Agent,
    AgentEnrollmentRequest,
    AgentEnrollmentResponse,
    AgentEnrollmentTokenCreate,
    AgentEnrollmentTokenCreated,
    AgentOS,
    AgentPluginInfo,
    AgentPublic,
    AgentsPublic,
    AgentStatus,
)
from powerbeacon.models.clusters import Cluster
from powerbeacon.models.generic import Message
from powerbeacon.services.agent_hub import (
    CLOSE_BAD_HELLO,
    CLOSE_UNAUTHORIZED,
    agent_hub,
)
from powerbeacon.services.inventory_service import can_manage_owned_resource, serialize_agent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["Agents"])

HELLO_TIMEOUT_SECONDS = 10
HEARTBEAT_INTERVAL_SECONDS = 30
MAX_PLUGINS = 64


def _get_agent_with_relationships(session: SessionDep, agent_id: uuid.UUID) -> Agent | None:
    statement = (
        select(Agent)
        .where(Agent.id == agent_id)
        .options(
            selectinload(Agent.cluster).selectinload(Cluster.owner),
            selectinload(Agent.devices),
        )
    )
    return session.exec(statement).first()


def _client_ip(host: str | None) -> str:
    return (host or "")[:45]


@router.post(
    "/enrollment-tokens",
    response_model=AgentEnrollmentTokenCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_enrollment_token(
    token_in: AgentEnrollmentTokenCreate,
    current_user: CurrentUser,
    session: SessionDep,
):
    """
    Create a one-time token that lets a new agent enroll.

    With `agent_id`, the token re-enrolls that existing agent instead (for example
    after reinstalling it): it keeps its cluster and devices, and its previous
    credentials stop working. The clear token is only returned here. Requires admin
    or superuser.
    """
    if current_user.role not in ("admin", "superuser"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can enroll agents",
        )

    if token_in.agent_id is not None and not agent_crud.get_agent_by_id(
        session=session, agent_id=token_in.agent_id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    enrollment_token, token = agent_crud.create_enrollment_token(
        session=session,
        created_by_id=current_user.id,
        expires_in_minutes=token_in.expires_in_minutes,
        agent_id=token_in.agent_id,
    )
    return AgentEnrollmentTokenCreated(
        id=enrollment_token.id,
        token=token,
        expires_at=agent_crud.as_utc(enrollment_token.expires_at),
        agent_id=enrollment_token.agent_id,
    )


@router.post(
    "/enroll",
    response_model=AgentEnrollmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def enroll_agent(
    enrollment: AgentEnrollmentRequest,
    request: Request,
    session: SessionDep,
):
    """
    Exchange a one-time enrollment token for agent credentials.

    Called once by a new agent. The returned token is stored by the agent and used
    to open its WebSocket; the backend only keeps its hash.
    """
    remote_ip = _client_ip(request.client.host if request.client else None)
    enrolled = agent_crud.enroll_agent(session=session, enrollment=enrollment, remote_ip=remote_ip)
    if enrolled is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired or already used enrollment token",
        )

    agent, token = enrolled
    # A re-enrolled agent's previous connection used credentials that are now void.
    await agent_hub.disconnect(agent.id)
    logger.info("Enrolled agent %s (%s) from %s", agent.hostname, agent.id, remote_ip)
    return AgentEnrollmentResponse(agent_id=str(agent.id), token=token)


def _authenticate_agent(token: str) -> uuid.UUID | None:
    with Session(engine) as session:
        agent = agent_crud.get_agent_by_token(session=session, token=token)
        return agent.id if agent else None


def _parse_plugins(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    plugins: list[dict[str, Any]] = []
    for item in raw[:MAX_PLUGINS]:
        try:
            plugins.append(AgentPluginInfo.model_validate(item).model_dump())
        except ValidationError:
            logger.warning("Ignoring malformed plugin description from agent: %r", item)
    return plugins


def _mark_connected(agent_id: uuid.UUID, hello: dict[str, Any], remote_ip: str) -> bool:
    with Session(engine) as session:
        agent = agent_crud.get_agent_by_id(session=session, agent_id=agent_id)
        if agent is None:
            return False
        hostname = hello.get("hostname")
        if isinstance(hostname, str) and 0 < len(hostname) <= 255:
            agent.hostname = hostname
        os_name = hello.get("os")
        if os_name in {item.value for item in AgentOS}:
            agent.os = AgentOS(os_name)
        version = hello.get("version")
        if isinstance(version, str) and len(version) <= 64:
            agent.version = version
        agent.plugins = _parse_plugins(hello.get("plugins"))
        agent.ip = remote_ip
        agent.status = AgentStatus.ONLINE
        agent.last_seen = datetime.now(UTC)
        session.add(agent)
        session.commit()
        return True


def _touch(agent_id: uuid.UUID) -> None:
    with Session(engine) as session:
        agent = agent_crud.get_agent_by_id(session=session, agent_id=agent_id)
        if agent is None:
            return
        agent.last_seen = datetime.now(UTC)
        agent.status = AgentStatus.ONLINE
        session.add(agent)
        session.commit()


def _mark_disconnected(agent_id: uuid.UUID) -> None:
    with Session(engine) as session:
        agent = agent_crud.get_agent_by_id(session=session, agent_id=agent_id)
        if agent is None:
            return
        agent.status = AgentStatus.OFFLINE
        agent.last_seen = datetime.now(UTC)
        session.add(agent)
        session.commit()


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization[len("Bearer ") :].strip()
    return token or None


@router.websocket("/ws")
async def agent_websocket(websocket: WebSocket):
    """
    Persistent connection opened by each agent (agent -> backend).

    The agent authenticates with `Authorization: Bearer <agent token>`, sends a
    `hello` message, then serves the backend's requests on this socket. See
    `powerbeacon.services.agent_hub` for the message format.
    """
    token = _bearer_token(websocket.headers.get("authorization"))
    agent_id = await asyncio.to_thread(_authenticate_agent, token) if token else None
    if agent_id is None:
        # Closing before accept() rejects the handshake with HTTP 403.
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return

    await websocket.accept()
    try:
        hello = json.loads(
            await asyncio.wait_for(websocket.receive_text(), timeout=HELLO_TIMEOUT_SECONDS)
        )
    except (TimeoutError, WebSocketDisconnect, ValueError):
        await _safe_close(websocket, CLOSE_BAD_HELLO)
        return
    if not isinstance(hello, dict) or hello.get("type") != "hello":
        await _safe_close(websocket, CLOSE_BAD_HELLO)
        return

    remote_ip = _client_ip(websocket.client.host if websocket.client else None)
    if not await asyncio.to_thread(_mark_connected, agent_id, hello, remote_ip):
        await _safe_close(websocket, CLOSE_UNAUTHORIZED)
        return

    connection = await agent_hub.attach(agent_id, websocket)
    logger.info("Agent %s connected from %s", agent_id, remote_ip)
    try:
        await connection.send_json(
            {
                "type": "welcome",
                "agent_id": str(agent_id),
                "heartbeat_interval": HEARTBEAT_INTERVAL_SECONDS,
            }
        )
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except ValueError:
                logger.warning("Agent %s sent invalid JSON", agent_id)
                continue
            if not isinstance(message, dict):
                continue
            message_type = message.get("type")
            if message_type == "response":
                agent_hub.handle_response(connection, message)
            elif message_type == "heartbeat":
                await asyncio.to_thread(_touch, agent_id)
            else:
                logger.debug("Agent %s sent unknown message type %r", agent_id, message_type)
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("Agent %s connection failed", agent_id)
    finally:
        if agent_hub.detach(connection):
            await asyncio.to_thread(_mark_disconnected, agent_id)
            logger.info("Agent %s disconnected", agent_id)


async def _safe_close(websocket: WebSocket, code: int) -> None:
    try:
        await websocket.close(code=code)
    except Exception:
        logger.debug("Agent websocket was already closed")


@router.get("", response_model=AgentsPublic)
async def list_agents(
    current_user: CurrentUser,
    session: SessionDep,
    skip: int = 0,
    limit: int = 100,
):
    """
    List all registered agents.

    Requires any authenticated user except viewers.
    """
    if current_user.role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions",
        )

    count_stmt = select(func.count()).select_from(Agent)
    count = session.exec(count_stmt).one()

    statement = (
        select(Agent)
        .options(
            selectinload(Agent.cluster).selectinload(Cluster.owner),
            selectinload(Agent.devices),
        )
        .offset(skip)
        .limit(limit)
    )
    agents = list(session.exec(statement).all())

    return AgentsPublic(agents=[serialize_agent(agent) for agent in agents], count=count)


@router.get("/{agent_id}", response_model=AgentPublic)
async def get_agent(
    agent_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
):
    """
    Get details of a specific agent.

    Requires any authenticated user except viewers.
    """
    if current_user.role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions",
        )

    agent = _get_agent_with_relationships(session, agent_id)

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found",
        )

    return serialize_agent(agent)


@router.delete("/{agent_id}")
async def delete_agent(
    agent_id: uuid.UUID,
    current_user: CurrentUser,
    session: SessionDep,
):
    """
    Delete an agent.

    Requires admin, superuser, or ownership of the agent's assigned cluster.
    This only removes the agent from the database, it does not uninstall it from the host.
    """
    agent = _get_agent_with_relationships(session, agent_id)

    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found",
        )

    owner_id = agent.cluster.owner_id if agent.cluster else None
    if not can_manage_owned_resource(current_user, owner_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to delete this agent",
        )

    success = agent_crud.delete_agent(session=session, agent_id=agent_id)
    if success:
        # Drop its live connection: its token no longer authenticates.
        await agent_hub.disconnect(agent_id)

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found",
        )

    return Message(message="Agent deleted successfully")
