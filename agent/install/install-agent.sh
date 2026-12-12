#!/bin/bash

# PowerBeacon Agent Installation Script for Linux
# Downloads the agent, enrolls it with a one-time token and installs it as a
# systemd service. The agent only opens outbound connections to the backend:
# no port has to be opened on this machine or its network.

set -e

# Configuration
BACKEND_URL="${BACKEND_URL:-http://localhost:8000}"
ENROLL_TOKEN="${AGENT_ENROLLMENT_TOKEN:-}"
INSTALL_DIR="/usr/local/bin"
STATE_DIR="/var/lib/powerbeacon-agent"
STATE_FILE="$STATE_DIR/state.json"
SERVICE_FILE="/etc/systemd/system/powerbeacon-agent.service"
BINARY_NAME="powerbeacon-agent"
# Exit status used by the agent when it needs a new enrollment token.
EXIT_NOT_ENROLLED=2

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

print_usage() {
    cat << 'EOF'
Usage: ./install-agent.sh [options]

Options:
  --backend <url>         Backend URL (default from BACKEND_URL or http://localhost:8000)
  --enroll-token <token>  One-time enrollment token created in the web UI
                          (default from AGENT_ENROLLMENT_TOKEN). Optional when
                          upgrading an agent that is already enrolled.
  -h, --help              Show this help message

Examples:
  sudo ./install-agent.sh --backend https://powerbeacon.example.com --enroll-token <token>
  curl -fsSL https://powerbeacon.example.com/install-agent.sh | sudo bash -s -- \
      --backend https://powerbeacon.example.com --enroll-token <token>
EOF
}

require_value() {
    if [ -z "$2" ] || [[ "$2" == --* ]]; then
        echo -e "${RED}Error: $1 requires a value${NC}"
        print_usage
        exit 1
    fi
}

# Parse CLI arguments (flags override env var defaults)
while [ "$#" -gt 0 ]; do
    case "$1" in
        --backend)
            require_value "$1" "$2"
            BACKEND_URL="$2"
            shift 2
            ;;
        --backend=*)
            BACKEND_URL="${1#*=}"
            shift
            ;;
        --enroll-token)
            require_value "$1" "$2"
            ENROLL_TOKEN="$2"
            shift 2
            ;;
        --enroll-token=*)
            ENROLL_TOKEN="${1#*=}"
            shift
            ;;
        --advertise-ip|--port)
            echo -e "${YELLOW}Warning: $1 is no longer used (the agent connects out to the backend); ignoring it${NC}"
            shift 2
            ;;
        --advertise-ip=*|--port=*)
            echo -e "${YELLOW}Warning: ${1%%=*} is no longer used; ignoring it${NC}"
            shift
            ;;
        -h|--help)
            print_usage
            exit 0
            ;;
        *)
            echo -e "${RED}Error: Unknown option: $1${NC}"
            print_usage
            exit 1
            ;;
    esac
done

# Check if running as root
if [ "$EUID" -ne 0 ]; then
    echo -e "${RED}Error: This script must be run as root${NC}"
    echo "Please run with sudo: sudo $0"
    exit 1
fi

if [ -z "$ENROLL_TOKEN" ] && [ ! -f "$STATE_FILE" ]; then
    echo -e "${RED}Error: an enrollment token is required for a new agent${NC}"
    echo "Create one in the web UI (Agents > Install Agent) and pass it with --enroll-token."
    exit 1
fi

echo -e "${GREEN}PowerBeacon Agent Installer${NC}"
echo "Backend URL: $BACKEND_URL"
echo ""

# Detect architecture
ARCH=$(uname -m)
case $ARCH in
    x86_64)
        ARCH="amd64"
        ;;
    aarch64|arm64)
        ARCH="arm64"
        ;;
    *)
        echo -e "${RED}Unsupported architecture: $ARCH${NC}"
        exit 1
        ;;
esac

# Download binary
echo -e "${YELLOW}Downloading agent binary...${NC}"
DOWNLOAD_URL="$BACKEND_URL/agents/linux-$ARCH"
TMP_BINARY=$(mktemp)
curl -fsSL "$DOWNLOAD_URL" -o "$TMP_BINARY" || {
    echo -e "${RED}Failed to download agent binary${NC}"
    rm -f "$TMP_BINARY"
    exit 1
}
chmod 755 "$TMP_BINARY"

echo -e "${YELLOW}Installing binary to $INSTALL_DIR...${NC}"
mv "$TMP_BINARY" "$INSTALL_DIR/$BINARY_NAME"

mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"

# Enroll now, so a bad token fails here rather than in the service logs. The
# token is consumed and never written to the service definition.
if [ -n "$ENROLL_TOKEN" ]; then
    echo -e "${YELLOW}Enrolling agent...${NC}"
    if ! "$INSTALL_DIR/$BINARY_NAME" -backend "$BACKEND_URL" -state-file "$STATE_FILE" \
        -enroll-token "$ENROLL_TOKEN" -enroll-only; then
        echo -e "${RED}✗ Enrollment failed${NC}"
        echo "Check the backend URL and create a new enrollment token if this one expired or was used."
        exit 1
    fi
fi

# Create systemd service file
echo -e "${YELLOW}Creating systemd service...${NC}"
cat > "$SERVICE_FILE" << EOF
[Unit]
Description=PowerBeacon Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
ExecStart=$INSTALL_DIR/$BINARY_NAME -backend $BACKEND_URL -state-file $STATE_FILE
Restart=always
RestartSec=10
# Exit status $EXIT_NOT_ENROLLED: credentials rejected, restarting would not help.
RestartPreventExitStatus=$EXIT_NOT_ENROLLED

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload

echo -e "${YELLOW}Enabling and starting service...${NC}"
systemctl enable powerbeacon-agent
systemctl restart powerbeacon-agent

sleep 2
if systemctl is-active --quiet powerbeacon-agent; then
    echo -e "${GREEN}✓ PowerBeacon Agent installed and running successfully!${NC}"
    echo ""
    echo "Service status: systemctl status powerbeacon-agent"
    echo "View logs: journalctl -u powerbeacon-agent -f"
    echo "Stop service: systemctl stop powerbeacon-agent"
    echo "Restart service: systemctl restart powerbeacon-agent"
else
    echo -e "${RED}✗ Service failed to start${NC}"
    echo "Check logs: journalctl -u powerbeacon-agent -n 50"
    exit 1
fi
