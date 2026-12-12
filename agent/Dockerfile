# ────────────────────────────────────────────────────────────────
# Stage 1: Build
# ────────────────────────────────────────────────────────────────
FROM golang:1.26 AS builder

# Build arguments for cross-compilation
ARG TARGETOS
ARG TARGETARCH

WORKDIR /app

COPY ./go.mod ./
COPY ./go.sum ./

RUN go mod download

# Copy the rest of the source
COPY . .

# Build static binary for target architecture using build script
RUN bash ./build.sh docker-cross

# ────────────────────────────────────────────────────────────────
# Stage 2: Runtime image
# ────────────────────────────────────────────────────────────────
FROM alpine:latest

# Reachability probing requires ping and neighbor-table inspection tools.
RUN apk add --no-cache \
  ca-certificates \
  iputils \
  iproute2

# Copy the binary
COPY --from=builder /app/build/powerbeacon-agent /powerbeacon-agent

# The agent only opens outbound connections: no port to expose.
# Credentials are written to the state file after enrollment; mount a volume on
# /var/lib/powerbeacon-agent so they survive container recreation.
VOLUME ["/var/lib/powerbeacon-agent"]

# Environment variable defaults — all overridable at runtime.
# AGENT_ENROLLMENT_TOKEN is only needed for the first start (or to re-enroll).
ENV BACKEND_URL=http://localhost:8000
ENV AGENT_STATE_FILE=/var/lib/powerbeacon-agent/state.json

ENTRYPOINT ["/powerbeacon-agent"]