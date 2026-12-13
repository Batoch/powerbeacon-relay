---
icon: lucide/cpu
tags:
  - Architecture
---

# Agent Architecture

The PowerBeacon Agent is a small, self-contained Go binary that runs inside each network whose devices PowerBeacon powers on. It acts as a relay: the backend decides what to do, the agent does it locally with one of its **plugins** (Wake-on-LAN, and Redfish for servers with a BMC such as iDRAC or iLO).

**The agent only opens outbound connections.** It enrolls once over HTTP(S), then keeps a WebSocket open to the backend and receives commands on it. Nothing listens on the agent host, so an agent works behind NAT, CGNAT or a firewall that blocks inbound traffic, and the web UI can be hosted anywhere the agents can reach.

```mermaid
flowchart LR
    UI["Browser"] --> Backend["Backend + UI<br/>(anywhere)"]
    A1["Agent: office LAN"] -- "WSS (outbound)" --> Backend
    A2["Agent: datacenter LAN"] -- "WSS (outbound)" --> Backend
    A1 -- "magic packet" --> PC1["PC-1"]
    A1 -- "magic packet" --> PC2["PC-2"]
    A2 -- "plugin" --> SRV["Server"]
```

## Why a Separate Agent?

Wake-on-LAN magic packets are broadcasts: they do not cross routers. Something on the same broadcast domain as the sleeping device has to send them. The same goes for management networks (iDRAC, IPMI) that are usually not reachable from outside. One agent per network covers this, and all agents report to the same backend.

Containers on Docker Desktop (Windows/macOS) cannot broadcast onto the physical LAN either, so run the agent natively or in a Linux container with host networking.

## Technology Stack

| Concern    | Library                   |
| ---------- | ------------------------- |
| Language   | Go 1.26                   |
| Transport  | gorilla/websocket 1.5     |
| WOL packet | stdlib `net` (UDP)        |
| Enrollment | stdlib `net/http`         |
| Probing    | `ping`, `ip neigh` / `arp`|

## Directory Structure

```
agent/
├── cmd/agent/main.go          # Flags, enrollment, plugin registration, run loop
├── internal/
│   ├── client/                # Enrollment + persistent WebSocket (reconnect, heartbeat)
│   ├── agent/                 # Dispatcher: backend method -> plugin or probe
│   ├── plugin/                # Plugin interface and registry
│   ├── plugins/
│   │   ├── redfishplugin/     # Redfish BMC plugin (iDRAC, iLO...)
│   │   └── wolplugin/         # Wake-on-LAN plugin
│   ├── state/                 # Credentials file (load/save, 0600)
│   ├── reachability/          # Device probe and network discovery
│   ├── network/               # Interface and hostname helpers
│   └── wol/                   # Magic packet construction and UDP send
└── install/                   # install-agent.sh / install-agent.ps1
```

## Lifecycle

```mermaid
flowchart TD
    Start["Agent started"] --> State{"State file<br/>present?"}
    State -->|"No, or new -enroll-token"| Enroll["POST /api/agents/enroll<br/>with one-time token"]
    Enroll -->|"201"| Save["Save agent id + token<br/>to state file (0600)"]
    Enroll -->|"401"| Exit2["Exit status 2<br/>(needs a new token)"]
    State -->|"Yes"| Connect
    Save --> Connect["Open WSS /api/agents/ws<br/>Authorization: Bearer token"]
    Connect -->|"403"| Exit2
    Connect --> Hello["Send hello<br/>(hostname, os, version, plugins)"]
    Hello --> Serve["Serve requests<br/>heartbeat every 30s"]
    Serve -->|"connection lost"| Backoff["Backoff 1s → 60s"]
    Backoff --> Connect
    Serve -->|"closed with 4401"| Exit2
```

## Enrollment

Administrators create enrollment tokens in the web UI (**Agents › Install Agent**), which calls `POST /api/agents/enrollment-tokens`. A token is:

- **single use**: consumed in the same transaction that creates the agent;
- **short-lived**: 60 minutes by default (5 minutes to 7 days);
- **stored hashed**: the backend keeps only its SHA-256.

The agent exchanges it once:

```http
POST /api/agents/enroll
{"enrollment_token": "...", "hostname": "relay-1", "os": "linux", "version": "2.0.0"}

201 Created
{"agent_id": "4f0c...", "token": "<agent secret>"}
```

The agent secret is written to the state file and never shown again; the backend stores its SHA-256 only.

**Re-enrollment.** A token created for an existing agent (**Re-enroll Agent** in the agent menu, or `agent_id` in the API call) gives that agent new credentials while keeping its identity, cluster and devices. Its previous credentials stop working and any live connection is closed. Use it after reinstalling an agent or moving it to a new machine, and to migrate agents from PowerBeacon 1.x.

The installers run `powerbeacon-agent -enroll-only` so that a bad token fails during installation and the token never appears in the service definition. When the agent starts with an `-enroll-token` it has already consumed (it remembers the token's hash), it simply uses its saved credentials.

## Connection Protocol

`GET /api/agents/ws` with `Authorization: Bearer <agent token>`. An unknown token is rejected during the handshake (HTTP 403). All messages are JSON text frames.

| Direction       | Message |
| --------------- | ------- |
| agent → backend | `{"type":"hello","hostname":"relay-1","os":"linux","version":"2.0.0","plugins":[...],"interfaces":[...]}` (first message, within 10 s) |
| backend → agent | `{"type":"welcome","agent_id":"...","heartbeat_interval":30}` |
| backend → agent | `{"type":"request","id":"<uuid>","method":"power.execute","params":{...}}` |
| agent → backend | `{"type":"response","id":"<uuid>","ok":true,"result":{...}}` or `{"type":"response","id":"<uuid>","ok":false,"error":"..."}` |
| agent → backend | `{"type":"heartbeat"}` |

Requests run concurrently on the agent (up to 16 at a time); responses carry the request id. The backend applies its own timeout per request (10 s for power actions, 60 s for discovery).

Close codes sent by the backend:

| Code | Meaning | Agent reaction |
| ---- | ------- | -------------- |
| 4000 | A newer connection of the same agent replaced this one | Reconnect |
| 4400 | Missing or malformed hello | Reconnect |
| 4401 | Agent deleted or re-enrolled | Stop with exit status 2 |

An agent is **online** exactly while its socket is open; the backend marks it offline on disconnect and marks every agent offline at startup until it reconnects.

!!! note "Single backend process"
    Live connections are held in the API process, so run the backend as a single worker process (the default for `fastapi run`). Several workers would need a shared message bus.

### Methods

| Method               | Params | Result |
| -------------------- | ------ | ------ |
| `power.execute`      | `{"plugin":"wol","action":"power_on","config":{...}}` | Plugin-specific |
| `reachability.probe` | `{"mac":"AA:BB:...","ip":"192.168.1.20"}` | `{"online":true,"resolved_ip":"..."}` |
| `network.discover`   | `{}` | `{"devices":[{"ip":"...","mac":"...","online":true,"hostname":"..."}]}` |

## Plugins

A plugin is one way of acting on a machine's power. Each one describes itself to the backend in the hello message:

```json
{
  "name": "wol",
  "version": "1.0.0",
  "description": "Wake-on-LAN magic packet broadcast on the agent's network",
  "actions": ["power_on"],
  "config_schema": {"type": "object", "required": ["mac"], "properties": {...}}
}
```

`actions` uses the standard names `power_on`, `power_off` (clean shutdown), `power_off_force`, `reboot` (clean restart), `reboot_force` and `status`. `config_schema` is a JSON Schema of the target config the plugin expects, so the UI can render the right form for any plugin. The backend stores the list per agent and shows it on the Agents page.

### `wol`

| Config key  | Default           | Description |
| ----------- | ----------------- | ----------- |
| `mac`       | (required)        | Target MAC: `AA:BB:CC:DD:EE:FF`, `AA-BB-...` or `AABBCC...` |
| `broadcast` | `255.255.255.255` | Broadcast address; the backend derives `x.y.z.255` from the device IP |
| `port`      | `9`               | UDP port |

The magic packet is 6 × `0xFF` followed by the MAC repeated 16 times (102 bytes).

### `redfish`

Drives a server through its BMC's [Redfish](https://www.dmtf.org/standards/redfish) API: Dell iDRAC, HPE iLO, Lenovo XClarity, Supermicro, OpenBMC. The agent reaches the BMC from its own network, so the BMC never has to be exposed to the backend.

| Config key        | Default    | Description |
| ----------------- | ---------- | ----------- |
| `host`            | (required) | `10.0.0.5`, `idrac.lan:8443` or `https://idrac.lan`. HTTPS when no scheme is given |
| `username`        | (required) | BMC account |
| `password`        | (required) | BMC password. Write-only: stored encrypted by the backend, never shown again |
| `system_id`       | —          | Member of `/redfish/v1/Systems` (e.g. `System.Embedded.1`). Only needed when the BMC manages several systems |
| `tls_skip_verify` | `false`    | Accept the BMC's certificate without checking it (most BMCs ship a self-signed one) |

| Action            | Redfish `ResetType` | When already in the target state |
| ----------------- | ------------------- | -------------------------------- |
| `power_on`        | `On`                | Nothing sent, `changed: false` |
| `power_off`       | `GracefulShutdown`  | Nothing sent, `changed: false` |
| `power_off_force` | `ForceOff`          | Nothing sent, `changed: false` |
| `reboot`          | `GracefulRestart`   | Refused while the server is off |
| `reboot_force`    | `ForceRestart`      | Refused while the server is off |
| `status`          | —                   | Returns `power_state`, `health`, `manufacturer`, `model`, `system_id` |

The plugin reads the allowed `ResetType` values from the system (or its `@Redfish.ActionInfo`) and refuses an action the BMC does not support instead of sending it; older iDRACs, for instance, have no `GracefulRestart`. It authenticates with HTTP Basic on every request, never follows redirects, and only follows `/redfish/...` links on the configured host.

### Writing a plugin

Implement `plugin.Plugin` in `internal/plugins/<name>` and register it in `cmd/agent/main.go`:

```go
type Plugin interface {
    Info() plugin.Info
    Execute(ctx context.Context, action string, config json.RawMessage) (map[string]any, error)
}
```

- Validate `config` yourself and wrap errors with `plugin.ErrInvalidConfig`.
- Honour `ctx`: the request is cancelled when the backend gives up or the agent stops.
- The registry rejects actions not listed in `Info().Actions` before calling `Execute`.
- Results must be JSON-serialisable; errors are returned to the backend as text, so never include secrets in them.

## Configuration

| Flag            | Environment variable     | Default | Description |
| --------------- | ------------------------ | ------- | ----------- |
| `-backend`      | `BACKEND_URL`            | (required) | Backend base URL, `http://` or `https://` |
| `-enroll-token` | `AGENT_ENROLLMENT_TOKEN` | | One-time token; only needed to enroll or re-enroll |
| `-state-file`   | `AGENT_STATE_FILE`       | see below | Credentials file |
| `-enroll-only`  | | `false` | Enroll, save credentials and exit (installers) |
| `-version`      | | | Print the version and exit |

Default state file: `/var/lib/powerbeacon-agent/state.json` (Linux), `/Library/Application Support/PowerBeacon/agent-state.json` (macOS), `%ProgramData%\PowerBeacon\agent-state.json` (Windows).

The 1.x flags `-port`, `-bind` and `-advertise-ip` are accepted and ignored.

## Installation

=== "Linux"

    ```bash
    curl -fsSL https://<backend>/install-agent.sh | sudo bash -s -- \
      --backend https://<backend> --enroll-token <token>
    ```

    Installs `/usr/local/bin/powerbeacon-agent` and a systemd unit with `RestartPreventExitStatus=2`, so an agent whose credentials were revoked stops instead of restarting in a loop.

=== "Windows"

    ```powershell
    powershell -ExecutionPolicy Bypass -Command "& { $(irm https://<backend>/install-agent.ps1) } -BackendURL 'https://<backend>' -EnrollToken '<token>'"
    ```

=== "Docker (Linux host)"

    ```bash
    docker run -d --name powerbeacon-agent --restart unless-stopped \
      --network host \
      -e BACKEND_URL=https://<backend> \
      -e AGENT_ENROLLMENT_TOKEN=<token> \
      -v powerbeacon-agent:/var/lib/powerbeacon-agent \
      ghcr.io/batoch/powerbeacon-relay-agent:latest
    ```

    Host networking is required for broadcasts. The volume keeps the credentials across container recreation.

## Supported Platforms

| OS      | Architectures |
| ------- | ------------- |
| Linux   | amd64, arm64  |
| macOS   | amd64, arm64  |
| Windows | amd64         |

## Relationship to Backend

The backend never connects to agents. Each device has a power method: an agent plugin (`power_plugin`, `wol` by default), its settings (`power_config`) and its secrets, stored encrypted (see [backend configuration](backend.md#configuration)).

- **Wake-on-LAN**: the backend sends `power.execute` to every connected agent associated with the device, concurrently, and reports which agents succeeded, failed or were offline.
- **Other plugins** (e.g. `redfish`): the backend merges the settings and the decrypted secrets into the config and sends it to one agent that reports the plugin, trying the next one only if that agent is offline or reports an error. After a timeout it stops, because the command may already have reached the BMC; `status` is the exception, as it is safe to retry.

The reachability poller and network discovery use the same socket.

### MAC address and online status

Only Wake-on-LAN needs a device's MAC address; with another power method it is optional. Each device also chooses where its online/offline badge comes from (`online_check`):

- **`ping`** (default): the poller sends `reachability.probe` with the device's IP and, when known, its MAC, which the agent uses to find the device in its neighbour table if its IP changed. With neither an IP nor a MAC the device stays offline.
- **`power_state`**: for power methods whose plugin has a `status` action (e.g. `redfish`). The poller runs `status` through a capable agent and shows the device online when the power state is `On`. No IP address is needed. A manual **Check power state** also refreshes the badge at once.

The poller runs every 60 seconds by default (Settings), one device after another; a power state read gives up after 20 seconds.
