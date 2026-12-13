"""Agent service: high-level commands sent to agents over their live connection."""

from __future__ import annotations

import logging
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from powerbeacon.models.agents import Agent
from powerbeacon.services.agent_hub import (
    AgentRequestError,
    AgentUnavailableError,
    agent_hub,
)

logger = logging.getLogger(__name__)

# Methods understood by agents.
METHOD_POWER_EXECUTE = "power.execute"
METHOD_REACHABILITY_PROBE = "reachability.probe"
METHOD_NETWORK_DISCOVER = "network.discover"


class AgentService:
    """Service for communicating with PowerBeacon agents."""

    def __init__(
        self,
        timeout_sec: float = 10.0,
        discovery_timeout_sec: float = 60.0,
    ):
        self.timeout_sec = timeout_sec
        self.discovery_timeout_sec = discovery_timeout_sec

    async def execute_power_action(
        self,
        agent: Agent,
        plugin: str,
        action: str,
        config: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Run a plugin action on an agent.

        The config may hold credentials: it is never logged.
        Raises AgentUnavailableError, AgentRequestError or TimeoutError.
        """
        logger.info("Dispatching %s.%s to agent %s (%s)", plugin, action, agent.hostname, agent.id)
        return await agent_hub.request(
            agent.id,
            METHOD_POWER_EXECUTE,
            {"plugin": plugin, "action": action, "config": config},
            timeout=timeout or self.timeout_sec,
        )

    async def dispatch_wol(
        self,
        agent: Agent,
        mac_address: str,
        broadcast_address: str = "255.255.255.255",
        port: int = 9,
    ) -> bool:
        """Ask an agent to send a Wake-on-LAN magic packet through its `wol` plugin."""
        try:
            await self.execute_power_action(
                agent,
                plugin="wol",
                action="power_on",
                config={"mac": mac_address, "broadcast": broadcast_address, "port": port},
            )
        except AgentUnavailableError:
            raise
        except (AgentRequestError, TimeoutError) as exc:
            logger.warning("WOL dispatch through agent %s failed: %s", agent.hostname, exc)
            return False
        return True

    def execute_power_action_from_thread(
        self,
        agent: Agent,
        plugin: str,
        action: str,
        config: dict[str, Any],
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Blocking execute_power_action for worker threads (e.g. the reachability poller).

        Raises AgentUnavailableError, AgentRequestError, TimeoutError or
        concurrent.futures.TimeoutError.
        """
        return agent_hub.request_from_thread(
            agent.id,
            METHOD_POWER_EXECUTE,
            {"plugin": plugin, "action": action, "config": config},
            timeout=timeout or self.timeout_sec,
        )

    def probe_device(
        self,
        agent: Agent,
        mac_address: str | None,
        ip_address: str | None = None,
    ) -> dict:
        """Ask an agent whether a device is reachable. Blocking: call from a worker thread."""
        params: dict[str, str] = {}
        if mac_address:
            params["mac"] = mac_address
        if ip_address:
            params["ip"] = ip_address
        try:
            return agent_hub.request_from_thread(
                agent.id, METHOD_REACHABILITY_PROBE, params, timeout=self.timeout_sec
            )
        except (AgentUnavailableError, AgentRequestError, TimeoutError, FutureTimeoutError) as e:
            logger.info("Reachability probe through agent %s failed: %s", agent.hostname, e)
            return {"online": False, "message": str(e)}

    async def discover_network(self, agent: Agent) -> dict:
        """Ask an agent to list the devices it can see on its local network."""
        try:
            payload = await agent_hub.request(
                agent.id, METHOD_NETWORK_DISCOVER, {}, timeout=self.discovery_timeout_sec
            )
        except (AgentUnavailableError, AgentRequestError, TimeoutError) as e:
            logger.warning("Network discovery through agent %s failed: %s", agent.hostname, e)
            return {"devices": [], "message": str(e)}
        logger.info(
            "Agent %s reported %d discovered device(s)",
            agent.hostname,
            len(payload.get("devices") or []),
        )
        return payload


agent_service = AgentService()
