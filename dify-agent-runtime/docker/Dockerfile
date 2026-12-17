# Go shellctl sandbox image — provides a sandboxed runtime environment
# with common dev tools (Node.js, Python, pnpm, uv) for agent-managed jobs.
#
# Build (from repository root):
#   docker build -f dify-agent-runtime/docker/Dockerfile -t dify-agent-local-sandbox:local .

# ── Go build stage ───────────────────────────────────────────────────────────
FROM golang:1.26 AS go-builder

WORKDIR /src
COPY dify-agent-runtime/go.mod dify-agent-runtime/go.sum ./
RUN go env -w GO111MODULE=on
RUN go env -w GOPROXY=https://goproxy.cn,direct
RUN go mod download
COPY dify-agent-runtime/ .
RUN CGO_ENABLED=0 go build -o /bin/shellctl ./cmd/shellctl && \
    CGO_ENABLED=0 go build -o /bin/shellctl-sanitize-pty ./cmd/sanitize-pty && \
    CGO_ENABLED=0 go build -o /bin/shellctl-runner-exit ./cmd/runner-exit && \
    CGO_ENABLED=0 go build -o /bin/shellctl-runner ./cmd/runner && \
    CGO_ENABLED=0 go build -o /bin/dify-agent ./cmd/dify-agent-cli

# ── difyctl build stage ──────────────────────────────────────────────────────
FROM oven/bun:1.4.2 AS difyctl-builder

ARG TARGETARCH
ARG COMMIT_SHA=unknown

WORKDIR /repo
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY patches ./patches
COPY cli/package.json ./cli/package.json

RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) pnpm_pkg="@pnpm/exe.linux-x64" ;; \
        arm64) pnpm_pkg="@pnpm/exe.linux-arm64" ;; \
        *) echo "Unsupported architecture for pnpm: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    pnpm_version="$(bun -e 'const pm = require("./package.json").packageManager || ""; const m = pm.match(/^pnpm@([^+]+)/); if (!m) process.exit(1); console.log(m[1])')"; \
    mkdir -p /tmp/pnpm-bin \
    && bun add --cwd /tmp/pnpm-bin "${pnpm_pkg}@${pnpm_version}" \
    && mv "/tmp/pnpm-bin/node_modules/${pnpm_pkg}/pnpm" /usr/local/bin/pnpm \
    && rm -rf /tmp/pnpm-bin \
    && pnpm --config.engine-strict=false install --frozen-lockfile --filter @langgenius/difyctl --prod --ignore-scripts

COPY cli/bin ./cli/bin
COPY cli/src ./cli/src
COPY cli/scripts ./cli/scripts
COPY cli/tsconfig.json ./cli/tsconfig.json
COPY skills/difyctl ./skills/difyctl

RUN set -eu; \
    case "${TARGETARCH}" in \
        amd64) bun_target="bun-linux-x64" ;; \
        arm64) bun_target="bun-linux-arm64" ;; \
        *) echo "Unsupported architecture for difyctl: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    bun cli/scripts/generate-command-tree.ts; \
    cli_version="$(bun -e 'console.log(require("./cli/package.json").version)')"; \
    cli_channel="$(bun -e 'console.log(require("./cli/package.json").difyctl.channel)')"; \
    build_date="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; \
    bun build /repo/cli/bin/run.ts \
        --asset /repo/skills/difyctl \
        --target="${bun_target}" \
        --compile \
        --minify \
        --define "__DIFYCTL_VERSION__=\"${cli_version}\"" \
        --define "__DIFYCTL_CHANNEL__=\"${cli_channel}\"" \
        --define "__DIFYCTL_COMMIT__=\"${COMMIT_SHA}\"" \
        --define "__DIFYCTL_BUILD_DATE__=\"${build_date}\"" \
        --define "__DIFYCTL_COMPILED__=true" \
        --outfile=/tmp/difyctl-bin \
    && mv /tmp/difyctl-bin /bin/difyctl

# ── Runtime stage ────────────────────────────────────────────────────────────
FROM python:3.13-slim-bookworm AS production

ARG NODE_VERSION=24.24.0
ARG PNPM_VERSION=11.9.0
ARG UV_VERSION=0.13.4

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN pip config set global.index-url https://mirrors.aliyun.com/pypi/simple/
RUN sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list.d/debian.sources
ENV UV_HTTP_TIMEOUT=7200
ENV UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        curl \
        file \
        git \
        iproute2 \
        jq \
        less \
        openssh-client \
        procps \
        ripgrep \
        tini \
        tmux \
        unzip \
        xz-utils \
        zip \
    && node_arch="$(dpkg --print-architecture)" \
    && case "${node_arch}" in \
        amd64) node_arch="x64" ;; \
        arm64) node_arch="arm64" ;; \
        *) echo "Unsupported Node.js architecture: ${node_arch}" >&2; exit 1 ;; \
    esac \
    && node_dist="node-v${NODE_VERSION}-linux-${node_arch}" \
    && curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/SHASUMS256.txt" \
    && curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/${node_dist}.tar.xz" \
    && grep " ${node_dist}.tar.xz\$" SHASUMS256.txt | sha256sum -c - \
    && tar -xJf "${node_dist}.tar.xz" -C /usr/local --strip-components=1 \
    && rm -f SHASUMS256.txt "${node_dist}.tar.xz" \
    && npm install --global "pnpm@${PNPM_VERSION}" \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir "uv==${UV_VERSION}"

# ── [staffos] 自定义依赖（内网 / 离线友好）────────────────────────────────────────────
# 把 skill 脚本需要的 apt / Python / Node.js 依赖在构建期烘焙进镜像，
# 使 agent 运行时无需访问外网安装依赖。
# 依赖清单见 docker/extras/*.txt，用法见 docker/extras/README.md。
#
# 构建参数：
#   EXTRA_PIP_INDEX_URL     内网 PyPI 镜像地址（如 https://nexus.corp/repository/pypi/simple）
#   EXTRA_PIP_TRUSTED_HOST  自签名证书的内网源主机名
#   EXTRA_NPM_REGISTRY      内网 npm registry 地址
ARG EXTRA_PIP_INDEX_URL=""
ARG EXTRA_PIP_TRUSTED_HOST=""
ARG EXTRA_NPM_REGISTRY=""
# Puppeteer downloads browsers outside the npm registry; allow build-time mirrors too.
ARG PUPPETEER_CHROME_DOWNLOAD_BASE_URL
ARG PUPPETEER_CHROME_HEADLESS_SHELL_DOWNLOAD_BASE_URL

# 镜像内置 wheelhouse：运行时 pip / uv 会额外从这里查找包，
# 因此 `uv run --with <pkg>` 和 `pip install --user <pkg>` 在断网环境下也能命中。
ENV DIFY_AGENT_WHEELHOUSE=/opt/dify-agent-tools/wheelhouse \
    PUPPETEER_CACHE_DIR=/opt/dify-agent-tools/puppeteer \
    PIP_FIND_LINKS=/opt/dify-agent-tools/wheelhouse \
    UV_FIND_LINKS=/opt/dify-agent-tools/wheelhouse

COPY docker/extras /tmp/extras

RUN set -eux; \
    mkdir -p "${DIFY_AGENT_WHEELHOUSE}"; \
    find /tmp/extras/wheelhouse -type f \( -name '*.whl' -o -name '*.tar.gz' \) \
        -exec cp -t "${DIFY_AGENT_WHEELHOUSE}" {} + ; \
    packages() { sed -e 's/#.*$//' -e 's/[[:space:]]*$//' -e '/^$/d' "$1"; }; \
    apt_packages="$(packages /tmp/extras/apt-packages.txt)"; \
    if [ -n "${apt_packages}" ]; then \
        apt-get update; \
        apt-get install -y --no-install-recommends ${apt_packages}; \
        rm -rf /var/lib/apt/lists/*; \
    fi; \
    if [ -n "$(packages /tmp/extras/requirements.txt)" ]; then \
        pip_args=""; \
        if [ -n "${EXTRA_PIP_INDEX_URL}" ]; then \
            pip_args="${pip_args} --index-url ${EXTRA_PIP_INDEX_URL}"; \
        fi; \
        if [ -n "${EXTRA_PIP_TRUSTED_HOST}" ]; then \
            pip_args="${pip_args} --trusted-host ${EXTRA_PIP_TRUSTED_HOST}"; \
        fi; \
        python -m pip install --no-cache-dir ${pip_args} -r /tmp/extras/requirements.txt; \
    fi; \
    npm_packages="$(packages /tmp/extras/npm-packages.txt)"; \
    if [ -n "${npm_packages}" ]; then \
        if [ -n "${EXTRA_NPM_REGISTRY}" ]; then \
            npm config set registry "${EXTRA_NPM_REGISTRY}"; \
        fi; \
        npm install --global ${npm_packages}; \
        npm cache clean --force; \
    fi; \
    chmod -R a+rX /opt/dify-agent-tools; \
    rm -rf /tmp/extras

# Go binaries
COPY --from=go-builder /bin/shellctl /usr/local/bin/shellctl
COPY --from=go-builder /bin/shellctl-sanitize-pty /usr/local/bin/shellctl-sanitize-pty
COPY --from=go-builder /bin/shellctl-runner-exit /usr/local/bin/shellctl-runner-exit
COPY --from=go-builder /bin/shellctl-runner /usr/local/bin/shellctl-runner
COPY --from=go-builder /bin/dify-agent /usr/local/bin/dify-agent

# Bundled difyctl binary (outside PATH) and read-only skill references
COPY --from=difyctl-builder --chmod=0755 /bin/difyctl /usr/local/libexec/dify-agent/difyctl
COPY skills/difyctl /usr/local/share/dify-agent/skills/difyctl

RUN useradd --create-home --shell /bin/sh dify \
    && mkdir -p /workspace \
    && chown dify:dify /home \
    && chown -R dify:dify /home/dify /workspace

USER dify
WORKDIR /home/dify

EXPOSE 5004

ENTRYPOINT ["/usr/bin/tini", "-g", "--"]
CMD ["shellctl", "serve", "--listen", "0.0.0.0:5004"]
