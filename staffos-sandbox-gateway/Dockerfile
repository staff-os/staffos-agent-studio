# staffos-sandbox-gateway — Enterprise Gateway for dify-agent.
#
# Build (from this directory):
#   docker build -t staffos-sandbox-gateway:local .
#
# For builds behind the GFW or on an internal network, use Dockerfile.cn.

FROM golang:1.26 AS builder

WORKDIR /src
COPY go.mod ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /bin/staffos-sandbox-gateway ./cmd/gateway

FROM alpine:3.21

# wget is only here for the container healthcheck.
RUN apk add --no-cache wget ca-certificates

COPY --from=builder /bin/staffos-sandbox-gateway /usr/local/bin/staffos-sandbox-gateway

# Runs as root on purpose: the gateway's only privileged dependency is the
# Docker socket, whose group id differs per host, so dropping to a fixed uid
# would just break access. Restrict what it can do at the socket instead — see
# the socket-proxy note in README.md.
EXPOSE 5010
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:5010/healthz || exit 1

ENTRYPOINT ["/usr/local/bin/staffos-sandbox-gateway"]
