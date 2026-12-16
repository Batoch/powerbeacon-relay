# PowerBeacon Agent

The PowerBeacon Agent is a lightweight relay that runs inside each network whose devices PowerBeacon powers on. It **only opens outbound connections**: it enrolls once with a one-time token, then keeps a WebSocket open to the backend and executes the backend's commands with its plugins. No port has to be opened or forwarded on the agent's network.

Full design and protocol: [`docs/docs/architecture/agent.md`](../docs/docs/architecture/agent.md).

## Features

- **Outbound-only transport**: persistent WebSocket to the backend, heartbeats, automatic reconnection with backoff
- **One-time enrollment**: single-use, expiring tokens created in the web UI; credentials stored in a `0600` state file
- **Plugins**: each power method is a plugin with declared actions and a JSON Schema of its config (`wol`, `redfish`)
- **Reachability probes and network discovery** on the agent's LAN
- **Cross-platform**: Linux, macOS and Windows

## Running

```bash
# First start: enroll with a token from Agents > Install Agent in the web UI
sudo ./powerbeacon-agent -backend https://powerbeacon.example.com -enroll-token <token>

# Later starts use the saved credentials
sudo ./powerbeacon-agent -backend https://powerbeacon.example.com
```

| Flag            | Environment variable     | Description |
| --------------- | ------------------------ | ----------- |
| `-backend`      | `BACKEND_URL`            | Backend base URL (required) |
| `-enroll-token` | `AGENT_ENROLLMENT_TOKEN` | One-time token, only needed to enroll or re-enroll |
| `-state-file`   | `AGENT_STATE_FILE`       | Credentials file (default `/var/lib/powerbeacon-agent/state.json` on Linux) |
| `-enroll-only`  |                          | Enroll, save credentials and exit (used by the installers) |
| `-version`      |                          | Print the version |

Exit status `2` means the backend rejected the agent's credentials (agent deleted or re-enrolled): create a new token and start the agent with `-enroll-token`.

## Installation

Use the commands shown in the web UI (**Agents › Install Agent**), which include a fresh enrollment token:

```bash
# Linux (systemd)
curl -fsSL https://<backend>/install-agent.sh | sudo bash -s -- --backend https://<backend> --enroll-token <token>
```

```powershell
# Windows (PowerShell as Administrator)
powershell -ExecutionPolicy Bypass -Command "& { $(irm https://<backend>/install-agent.ps1) } -BackendURL 'https://<backend>' -EnrollToken '<token>'"
```

### Docker (Linux host)

```bash
docker run -d --name powerbeacon-agent --restart unless-stopped \
  --network host \
  -e BACKEND_URL=https://<backend> \
  -e AGENT_ENROLLMENT_TOKEN=<token> \
  -v powerbeacon-agent:/var/lib/powerbeacon-agent \
  ghcr.io/batoch/powerbeacon-relay-agent:latest
```

Host networking is required for broadcasts to reach the LAN; Docker Desktop (Windows/macOS) cannot broadcast onto the physical network.

## Building

Requires Go 1.26.

```bash
make local            # build/powerbeacon-agent for this machine
make build            # linux amd64/arm64, windows amd64, darwin amd64/arm64
./build.sh all        # same, without make
```

Multi-arch image:

```bash
docker buildx build --platform linux/amd64,linux/arm64 -t <agent-image> --push .
```

## Testing

```bash
go test ./...
go test -race ./...
```

`internal/client` tests run the agent against an in-process fake backend (enrollment, handshake rejection, request/response, reconnection).

## Adding a plugin

1. Create `internal/plugins/<name>` implementing `plugin.Plugin` (`Info()` with its actions and config JSON Schema, `Execute(ctx, action, config)`).
2. Register it in `cmd/agent/main.go` with `mustRegister(plugins, <name>.New())`.
3. Validate the config yourself (wrap errors with `plugin.ErrInvalidConfig`), honour `ctx`, and never put secrets in returned errors.

See `internal/plugins/wolplugin` for a complete example.

## Security

- The agent accepts no inbound connections.
- Enrollment tokens are single use and expire; the backend stores only hashes of enrollment and agent tokens.
- Use an `https://` backend URL in production so the agent token travels over TLS.
- The agent only runs the methods listed in the protocol (`power.execute` through registered plugins, `reachability.probe`, `network.discover`); there is no generic command execution.
