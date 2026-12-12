---
description: "Use when editing Go agent startup/runtime code, plugins, networking logic, enrollment or the backend connection. Protects the outbound-only transport, plugin contracts, credential handling and host-LAN assumptions."
name: "Agent Runtime And Network Guarantees"
applyTo:
  - "agent/cmd/**"
  - "agent/internal/**"
---

# Agent Runtime And Network Guarantees

## Transport And Security

- The agent never listens on a port. Every connection is opened by the agent: enrollment over HTTP(S), then the WebSocket to /api/agents/ws.
- Only serve the protocol methods (power.execute, reachability.probe, network.discover). Never add generic command execution.
- Keep credentials in the state file with 0600 permissions; never log tokens or put secrets in errors returned to the backend.
- Rejected credentials (handshake 403 or close code 4401) end the agent with exit status 2; do not retry them in a loop.

## Plugins

- Power actions go through plugins registered in agent/internal/plugin. A plugin declares its actions (power_on, power_off, reboot, status) and a JSON Schema of its config.
- Plugins validate their own config (wrap errors with plugin.ErrInvalidConfig) and honour context cancellation.

## Lifecycle Guarantees

- Preserve reconnection with exponential backoff, heartbeats, and graceful shutdown on SIGINT/SIGTERM.
- Keep enrollment idempotent across restarts: a consumed enrollment token must not trigger a new enrollment.

## Network Assumptions

- Maintain host-LAN execution assumptions for Wake-on-LAN packet delivery.
- Do not redesign agent networking in ways that depend on Docker Desktop container broadcast behavior.

## Code Organization

- Keep command bootstrap concerns in agent/cmd and operational logic in agent/internal packages.
- Keep protocol changes in step with backend/powerbeacon/services/agent_hub.py and docs/docs/architecture/agent.md, with tests on both sides.
