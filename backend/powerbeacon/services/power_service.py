"""Power actions on devices, carried out by their agents' plugins."""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass, field
from typing import Any

from powerbeacon.core.credentials import CredentialsUnreadableError, decrypt_secrets
from powerbeacon.models.agents import Agent
from powerbeacon.models.clusters import Cluster
from powerbeacon.models.devices import DEFAULT_POWER_PLUGIN, Device, PowerAction
from powerbeacon.services.agent_hub import AgentRequestError, AgentUnavailableError, agent_hub
from powerbeacon.services.agent_service import agent_service

logger = logging.getLogger(__name__)

# BMCs can take several seconds per Redfish call; Wake-on-LAN is immediate.
PLUGIN_ACTION_TIMEOUT_SEC = 45.0
# The poller checks devices one after another: do not let one BMC hold it up.
POWER_STATE_POLL_TIMEOUT_SEC = 20.0
# Redfish power state that counts as online.
POWER_STATE_ON = "On"


class PowerActionNotSupportedError(Exception):
    """The device's power plugin cannot perform the requested action."""


class NoCapableAgentError(Exception):
    """None of the device's agents has the plugin (or action) it needs."""


@dataclass
class DevicePowerResult:
    successful_agents: list[str] = field(default_factory=list)
    failed_agents: list[str] = field(default_factory=list)
    offline_agents: list[str] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    # Payload returned by the plugin on the agent that succeeded (first one for WOL).
    result: dict[str, Any] | None = None

    @property
    def attempted_count(self) -> int:
        return len(self.successful_agents) + len(self.failed_agents) + len(self.offline_agents)


@dataclass
class ClusterWakeResult:
    device_results: dict[str, DevicePowerResult] = field(default_factory=dict)

    @property
    def successful_device_count(self) -> int:
        return sum(1 for result in self.device_results.values() if result.successful_agents)

    @property
    def failed_device_count(self) -> int:
        return sum(1 for result in self.device_results.values() if not result.successful_agents)


def _advertised_actions(agent: Agent, plugin: str) -> list[str] | None:
    """Actions the agent reported for a plugin, or None when it lacks the plugin."""
    for info in agent.plugins or []:
        if info.get("name") == plugin:
            return list(info.get("actions") or [])
    return None


def is_powered_on(status_result: dict[str, Any] | None) -> bool:
    """Read a plugin's status result: online when the power state is "On"."""
    return bool(status_result) and status_result.get("power_state") == POWER_STATE_ON


class PowerService:
    @staticmethod
    def get_broadcast_address(device: Device) -> str:
        if not device.ip_address:
            return "255.255.255.255"

        parts = device.ip_address.split(".")
        if len(parts) != 4:
            return "255.255.255.255"

        parts[3] = "255"
        return ".".join(parts)

    @staticmethod
    def capable_agents(device: Device, action: PowerAction) -> list[Agent]:
        """The device's agents whose plugins can carry out the action."""
        plugin = device.power_plugin or DEFAULT_POWER_PLUGIN
        if plugin == DEFAULT_POWER_PLUGIN:
            # Every agent ships the Wake-on-LAN plugin.
            return list(device.agents)
        return [
            agent
            for agent in device.agents
            if action.value in (_advertised_actions(agent, plugin) or [])
        ]

    async def run(self, device: Device, action: PowerAction) -> DevicePowerResult:
        """Carry out a power action on a device through its agents.

        Raises PowerActionNotSupportedError, NoCapableAgentError, or
        CredentialsUnreadableError when the stored secrets cannot be decrypted.
        """
        plugin = device.power_plugin or DEFAULT_POWER_PLUGIN
        if plugin == DEFAULT_POWER_PLUGIN:
            if action != PowerAction.POWER_ON:
                raise PowerActionNotSupportedError(
                    "Wake-on-LAN can only power a device on. "
                    "Configure another power method (e.g. Redfish) for other actions."
                )
            if not device.mac_address:
                raise PowerActionNotSupportedError("Wake-on-LAN needs the device's MAC address.")
            return await self._wake_on_lan(device)

        agents = self.capable_agents(device, action)
        if not agents:
            raise NoCapableAgentError(
                f"None of the device's agents can run '{action.value}' with the "
                f"'{plugin}' plugin. Update or assign an agent that has it."
            )
        config = {**(device.power_config or {}), **decrypt_secrets(device.power_secrets_encrypted)}
        return await self._first_successful(device, plugin, action, config, agents)

    async def _first_successful(
        self,
        device: Device,
        plugin: str,
        action: PowerAction,
        config: dict[str, Any],
        agents: list[Agent],
    ) -> DevicePowerResult:
        """Try the agents one at a time until one succeeds.

        Unlike Wake-on-LAN, sending a BMC command through several agents would
        run it several times, so the next agent is only tried when the previous
        one could not do it.
        """
        result = DevicePowerResult()
        connected_first = sorted(
            agents, key=lambda a: (not agent_hub.is_connected(a.id), a.hostname)
        )
        for agent in connected_first:
            if not agent_hub.is_connected(agent.id):
                result.offline_agents.append(agent.hostname)
                continue
            try:
                result.result = await agent_service.execute_power_action(
                    agent, plugin, action.value, config, timeout=PLUGIN_ACTION_TIMEOUT_SEC
                )
            except AgentUnavailableError:
                result.offline_agents.append(agent.hostname)
                continue
            except AgentRequestError as exc:
                result.failed_agents.append(agent.hostname)
                result.errors[agent.hostname] = str(exc)
                logger.warning(
                    "%s.%s for device %s failed on agent %s: %s",
                    plugin,
                    action.value,
                    device.name,
                    agent.hostname,
                    exc,
                )
                continue
            except TimeoutError:
                result.failed_agents.append(agent.hostname)
                result.errors[agent.hostname] = "timed out"
                if action != PowerAction.STATUS:
                    # The command may still have reached the BMC: do not send it twice.
                    break
                continue
            result.successful_agents.append(agent.hostname)
            break
        return result

    async def _wake_on_lan(self, device: Device) -> DevicePowerResult:
        """Fan the magic packet out to every connected agent of the device, concurrently."""
        result = DevicePowerResult()
        broadcast_address = self.get_broadcast_address(device)

        async def wake_through(agent: Agent) -> None:
            if not agent_hub.is_connected(agent.id):
                result.offline_agents.append(agent.hostname)
                return
            try:
                woke = await agent_service.dispatch_wol(
                    agent=agent,
                    mac_address=device.mac_address,
                    broadcast_address=broadcast_address,
                )
            except AgentUnavailableError:
                result.offline_agents.append(agent.hostname)
                return
            if woke:
                result.successful_agents.append(agent.hostname)
            else:
                result.failed_agents.append(agent.hostname)

        await asyncio.gather(*(wake_through(agent) for agent in device.agents))
        return result

    def read_power_state_from_thread(self, device: Device) -> bool | None:
        """Whether the device is powered on, according to its power plugin.

        Blocking: for worker threads. Asks the capable agents one after another
        and returns None when none of them could tell.
        """
        plugin = device.power_plugin or DEFAULT_POWER_PLUGIN
        if plugin == DEFAULT_POWER_PLUGIN:
            return None
        try:
            secrets = decrypt_secrets(device.power_secrets_encrypted)
        except CredentialsUnreadableError as exc:
            logger.warning("Power state of %s: %s", device.name, exc)
            return None
        config = {**(device.power_config or {}), **secrets}
        for agent in sorted(
            self.capable_agents(device, PowerAction.STATUS), key=lambda a: a.hostname.lower()
        ):
            if not agent_hub.is_connected(agent.id):
                continue
            try:
                result = agent_service.execute_power_action_from_thread(
                    agent,
                    plugin,
                    PowerAction.STATUS.value,
                    config,
                    timeout=POWER_STATE_POLL_TIMEOUT_SEC,
                )
            except (
                AgentUnavailableError,
                AgentRequestError,
                TimeoutError,
                FutureTimeoutError,
            ) as exc:
                logger.info(
                    "Power state of %s through agent %s failed: %s",
                    device.name,
                    agent.hostname,
                    exc,
                )
                continue
            return is_powered_on(result)
        return None

    async def dispatch_device_wake(self, device: Device) -> DevicePowerResult:
        """Power a device on with whatever power method it uses."""
        return await self.run(device, PowerAction.POWER_ON)

    async def dispatch_cluster_wake(self, cluster: Cluster) -> ClusterWakeResult:
        devices = list(cluster.devices)

        async def wake(device: Device) -> DevicePowerResult:
            try:
                return await self.dispatch_device_wake(device)
            except Exception as exc:
                logger.warning("Cluster wake: device %s skipped: %s", device.name, exc)
                return DevicePowerResult()

        results = await asyncio.gather(*(wake(device) for device in devices))
        return ClusterWakeResult(
            device_results={str(device.id): res for device, res in zip(devices, results)}
        )


power_service = PowerService()
