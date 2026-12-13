# Changelog

All notable changes to the PowerBeacon Agent will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.0] - Unreleased

### Changed
- The agent no longer listens on a port. It keeps an outbound WebSocket to the
  backend (`/api/agents/ws`) and serves requests on it, with heartbeats and
  reconnection with exponential backoff.
- Power actions go through plugins (`internal/plugin`); Wake-on-LAN is the
  `wol` plugin. Plugins are announced to the backend with their actions and
  a JSON Schema of their config.

### Added
- `redfish` plugin: power on, shut down, restart, force off/restart and power
  state of servers through their BMC's Redfish API (iDRAC, iLO, XClarity,
  Supermicro, OpenBMC).
- Standard actions `power_off_force` and `reboot_force`.
- `reachability.probe` accepts an IP address alone, for devices without a
  known MAC address.
- One-time token enrollment (`-enroll-token`, `-enroll-only`) and a state
  file for credentials (`-state-file`).
- Exit status 2 when the backend rejects the credentials.

### Removed
- HTTP API (`/wol`, `/health`, `/info`), registration by hostname and the
  `-port`, `-bind` and `-advertise-ip` options (still accepted, ignored).

## [1.0.0] - 2024-03-07

### Added
- Initial release of PowerBeacon Agent
- Wake-on-LAN packet generation and transmission
- MAC address parsing (supports colon, hyphen, and no-separator formats)
- Magic packet construction (6 bytes 0xFF + 16 repetitions of MAC)
- UDP broadcast packet sending
- Network interface detection and enumeration
- Automatic broadcast address calculation
- Backend registration with retry logic
- Heartbeat system (30-second interval)
- HTTP API server (localhost:18080)
- POST /wol endpoint for Wake-on-LAN requests
- GET /health endpoint for health checks
- GET /info endpoint for agent information
- Bearer token authentication
- Logging middleware for HTTP requests
- CORS middleware for cross-origin requests
- Graceful shutdown handling (SIGTERM/SIGINT)
- Cross-platform support (Linux, Windows, macOS)
- Build scripts (Makefile, build.sh, build.ps1)
- Cross-compilation support for all platforms
- Linux installation script (systemd service)
- Windows installation script (Windows service)
- Comprehensive test suite for WOL and network packages
- Development documentation
- Quick start guide
- Docker integration guide
- Example configuration files

### Features
- **Lightweight**: <20MB memory usage, <100ms startup time
- **High Performance**: >1000 WOL packets/sec throughput
- **Secure**: Localhost-only binding, token authentication
- **Reliable**: Automatic reconnection, heartbeat monitoring
- **Cross-Platform**: Single binary for Windows, Linux, macOS
- **Zero Dependencies**: Static binary with no external requirements

### Security
- Agent binds only to 127.0.0.1 (localhost)
- Bearer token authentication for all WOL requests
- No external network exposure
- Secure backend communication with token

### Developer Experience
- Comprehensive test coverage
- Multiple build options (Make, shell scripts, manual)
- Development documentation
- Code examples and guides
- Easy local development setup

## [Unreleased]

### Planned Features
- [ ] Configuration file support (YAML/JSON)
- [ ] Task polling mode (alternative to push-based WOL)
- [ ] Device discovery on local network
- [ ] Scheduled wake operations
- [ ] Multiple backend support
- [ ] Agent health metrics and monitoring
- [ ] Web UI for agent management
- [ ] Logging to file with rotation
- [ ] TLS/HTTPS support for backend communication
- [ ] Agent update mechanism
- [ ] IPv6 support
- [ ] macOS launchd service support
- [ ] Docker container support (experimental)
- [ ] Prometheus metrics endpoint
- [ ] Webhook notifications
- [ ] Rate limiting for WOL requests

### Known Issues
- None reported

### Breaking Changes
- None

---

## Version History

- **1.0.0** (2024-03-07) - Initial release

[1.0.0]: https://github.com/kotsiossp97/powerbeacon/releases/tag/v1.0.0
[Unreleased]: https://github.com/Batoch/powerbeacon-relay/compare/v2.0.0...HEAD
