"""In-memory hub of live agent WebSocket connections.

Agents open an outbound WebSocket to the backend (``/api/agents/ws``) and keep it
open. The backend never connects to agents: every command travels down that
socket as a JSON request and the agent answers with a JSON response carrying the
same id.

Wire format (JSON text frames)::

    agent  -> backend  {"type": "hello", "hostname": ..., "os": ..., "version": ...,
                        "plugins": [{"name": "wol", "actions": ["power_on"], ...}]}
    backend -> agent   {"type": "welcome", "agent_id": ..., "heartbeat_interval": 30}
    backend -> agent   {"type": "request", "id": "<uuid>", "method": "power.execute",
                        "params": {...}}
    agent  -> backend  {"type": "response", "id": "<uuid>", "ok": true, "result": {...}}
    agent  -> backend  {"type": "response", "id": "<uuid>", "ok": false, "error": "..."}
    agent  -> backend  {"type": "heartbeat"}

The hub lives in the API process, so the backend must run a single worker
process (the default for ``fastapi run``). Spreading agents over several workers
would need a shared bus (e.g. Redis) and is out of scope for now.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from starlette.websockets import WebSocket

logger = logging.getLogger(__name__)

# Close codes sent to agents (4000-4999 is the application range).
CLOSE_REPLACED = 4000
CLOSE_BAD_HELLO = 4400
CLOSE_UNAUTHORIZED = 4401


class AgentUnavailableError(Exception):
    """The agent has no live connection, or it dropped while a request was pending."""


class AgentRequestError(Exception):
    """The agent received the request but reported a failure."""


@dataclass
class AgentConnection:
    agent_id: uuid.UUID
    websocket: WebSocket
    connected_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    pending: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send_json(self, payload: dict[str, Any]) -> None:
        async with self.send_lock:
            await self.websocket.send_json(payload)

    def fail_pending(self, reason: str) -> None:
        for future in self.pending.values():
            if not future.done():
                future.set_exception(AgentUnavailableError(reason))
        self.pending.clear()


class AgentHub:
    def __init__(self) -> None:
        self._connections: dict[uuid.UUID, AgentConnection] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the server loop so worker threads can submit requests to it."""
        self._loop = loop

    def is_connected(self, agent_id: uuid.UUID) -> bool:
        return agent_id in self._connections

    def connected_agent_ids(self) -> set[uuid.UUID]:
        return set(self._connections)

    async def attach(self, agent_id: uuid.UUID, websocket: WebSocket) -> AgentConnection:
        """Register a new live connection, replacing any older one for the same agent."""
        previous = self._connections.get(agent_id)
        connection = AgentConnection(agent_id=agent_id, websocket=websocket)
        self._connections[agent_id] = connection
        if previous is not None:
            logger.info("Agent %s reconnected; closing its previous connection", agent_id)
            previous.fail_pending("agent connection replaced")
            try:
                await previous.websocket.close(code=CLOSE_REPLACED)
            except Exception:
                logger.debug("Previous connection of agent %s was already closed", agent_id)
        return connection

    def detach(self, connection: AgentConnection) -> bool:
        """Forget a connection. Returns True if it was the agent's current one."""
        connection.fail_pending("agent disconnected")
        if self._connections.get(connection.agent_id) is connection:
            del self._connections[connection.agent_id]
            return True
        return False

    async def disconnect(self, agent_id: uuid.UUID, code: int = CLOSE_UNAUTHORIZED) -> None:
        """Close an agent's live connection, e.g. after the agent was deleted."""
        connection = self._connections.pop(agent_id, None)
        if connection is None:
            return
        connection.fail_pending("agent disconnected by the backend")
        try:
            await connection.websocket.close(code=code)
        except Exception:
            logger.debug("Connection of agent %s was already closed", agent_id)

    async def close_all(self) -> None:
        for agent_id in list(self._connections):
            await self.disconnect(agent_id, code=1001)

    def handle_response(self, connection: AgentConnection, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        if not isinstance(request_id, str):
            logger.warning("Agent %s sent a response without an id", connection.agent_id)
            return
        future = connection.pending.get(request_id)
        if future is None or future.done():
            logger.debug("Agent %s answered unknown request %s", connection.agent_id, request_id)
            return
        if message.get("ok"):
            result = message.get("result")
            future.set_result(result if isinstance(result, dict) else {})
        else:
            future.set_exception(AgentRequestError(str(message.get("error") or "agent error")))

    async def request(
        self,
        agent_id: uuid.UUID,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """Send a request to an agent and wait for its response.

        Raises AgentUnavailableError, AgentRequestError or TimeoutError.
        """
        connection = self._connections.get(agent_id)
        if connection is None:
            raise AgentUnavailableError("agent is not connected")

        request_id = uuid.uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        connection.pending[request_id] = future
        try:
            try:
                await connection.send_json(
                    {
                        "type": "request",
                        "id": request_id,
                        "method": method,
                        "params": params or {},
                    }
                )
            except Exception as exc:
                raise AgentUnavailableError(f"failed to send request: {exc}") from exc
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            connection.pending.pop(request_id, None)

    def request_from_thread(
        self,
        agent_id: uuid.UUID,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """Blocking variant of request() for code running in a worker thread."""
        if self._loop is None or self._loop.is_closed():
            raise AgentUnavailableError("agent hub is not running")
        future = asyncio.run_coroutine_threadsafe(
            self.request(agent_id, method, params, timeout), self._loop
        )
        return future.result(timeout=timeout + 1)


agent_hub = AgentHub()
