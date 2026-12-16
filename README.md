[![Docker Image CI/CD](https://github.com/Batoch/powerbeacon-relay/actions/workflows/docker-image.yml/badge.svg)](https://github.com/Batoch/powerbeacon-relay/actions/workflows/docker-image.yml)
[![Agent Docker Image CI/CD](https://github.com/Batoch/powerbeacon-relay/actions/workflows/agent-image.yml/badge.svg)](https://github.com/Batoch/powerbeacon-relay/actions/workflows/agent-image.yml)
[![Documentation](https://github.com/Batoch/powerbeacon-relay/actions/workflows/docs.yml/badge.svg)](https://github.com/Batoch/powerbeacon-relay/actions/workflows/docs.yml)

<p align="center">
   <img src="https://raw.githubusercontent.com/Batoch/powerbeacon-relay/refs/heads/main/docs/docs/assets/banner-900x300.png" alt="PowerBeacon banner" width="760" />
</p>

# PowerBeacon

[GitHub Repository](https://github.com/Batoch/powerbeacon-relay) | [Report an Issue](https://github.com/Batoch/powerbeacon-relay/issues) | [Documentation](https://batoch.github.io/powerbeacon-relay/)

**A Centralized Wake-on-LAN (WoL) Orchestration Platform**

> [!NOTE]
> **This is a fork of [kotsiossp97/powerbeacon](https://github.com/kotsiossp97/powerbeacon)** (MIT) that turns it into a multi-site remote power platform:
>
> - **Agents connect out to the backend** over a persistent WebSocket. Nothing listens on the agent host, so relays work behind NAT/CGNAT and the web UI can be hosted on a different network than the relays.
> - **One-time enrollment tokens** replace hostname-based registration; the backend stores only token hashes.
> - **Power plugins** on the agent: Wake-on-LAN, and Redfish for servers with a BMC (iDRAC, iLO...): power on, shut down, restart, force off/restart and power state. BMC passwords are stored encrypted.
>
> Agents 1.x cannot talk to this backend. Upgrade each agent and re-enroll it from the Agents page (**Re-enroll Agent** keeps its cluster and devices). See [Agent Architecture](docs/docs/architecture/agent.md).

PowerBeacon is a self-hosted Wake-on-LAN orchestration platform built around three layers: a FastAPI backend, a React frontend, and one or more Go agents that run close to the target LAN.

## Current domain model

- Clusters group related devices and agents.
- Devices belong to zero or one cluster.
- Devices can be associated with multiple agents.
- A wake request fans out through every associated online agent for the target device.
- Cluster detail pages allow waking one device or the whole cluster.

## Core capabilities

- Cluster management for organizing devices and agents
- Multi-agent Wake-on-LAN delivery for individual devices
- Cluster-level wake orchestration
- Outbound-only agents with one-time enrollment, live connection status and re-enrollment
- Agent plugins announced to the backend with their actions and config schema: Wake-on-LAN, and Redfish for servers with a BMC (iDRAC, iLO, XClarity, Supermicro, OpenBMC)
- Per-device power method; plugin secrets (BMC passwords) encrypted at rest and never returned by the API
- MAC address only required for Wake-on-LAN; online status from a ping or from the BMC's power state, per device
- Local auth and OIDC authentication
- Responsive UI for devices, clusters, agents, users, and settings

## Architecture summary

```text
Browser -> Frontend + Backend API  <== WebSocket opened by the agent ==  PowerBeacon Agent -> plugin (WOL broadcast) -> Target device
```

The backend stays the control plane. It never sends magic packets directly and never connects to agents: each agent keeps an outbound WebSocket to the backend and receives its commands on it. Run one agent per network; all of them show up in the same UI.

## Quick start

### Docker Compose

```bash
docker compose up -d
```

### Development Compose

```bash
docker compose -f docker-compose.dev.yml up -d
```

### Local development

Backend:

```bash
cd backend
uv run fastapi run dev main.py
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

Agent:

```bash
cd agent
make deps
make run
```

## Development note

The schema has been refactored directly for the current development phase. If you still have a database from the older single-agent device model, reset it before starting this version of the app.

## Agent container image

- Dedicated image: `ghcr.io/batoch/powerbeacon-relay-agent` (GitHub Container Registry; also pushed to Docker Hub when the `DOCKERHUB_*` secrets are set)
- Multi-architecture support: `linux/amd64` and `linux/arm64`
- Built and published by the dedicated GitHub Actions workflow in `.github/workflows/agent-image.yml`
- On tag pushes, the workflow builds the agent image only when there are changes under `agent/`

## Key API routes

- `POST /api/auth/login`
- `GET /api/devices`, `POST /api/devices/{id}/wake` and `POST /api/devices/{id}/power/{action}` (`power_on`, `power_off`, `power_off_force`, `reboot`, `reboot_force`, `status`)
- `GET /api/clusters`, `GET /api/clusters/{id}`, and `POST /api/clusters/{id}/wake`
- `GET /api/agents`, `POST /api/agents/enrollment-tokens`, `POST /api/agents/enroll`, and the agent WebSocket `GET /api/agents/ws`

## Wake behavior

When a device is woken, PowerBeacon resolves every agent associated with that device and attempts dispatch through all connected agents, concurrently. This improves reliability when the same machine can be reached from multiple relay hosts or overlapping network segments.

## Documentation

- Interactive API docs: `http://localhost:8000/api/docs`
- Project docs: [PowerBeacon Documentation](https://batoch.github.io/powerbeacon-relay/)

## License

MIT

---

<div align="center">
  <a href="https://outvote.lol/p/portfolio-konstantinos-online?ref=badge" target="_blank">
    <img src="https://outvote.lol/badge.svg?theme=dark" alt="Outvote" width="190" height="48" />
  </a>
  <a href="https://twelve.tools/portfolio-konstantinos-online-powerbeacon" target="_blank">
    <img src="https://twelve.tools/badge2-dark.svg" alt="Twelve Tools" width="190" height="48" />
  </a>
</div>