# AgentStudio ARM 环境离线安装部署手册

> **版本**：1.16.1
> **适用架构**：ARM64 (aarch64)
> **部署方式**：Docker Compose 离线部署

### 交付物下载

从获授权的交付渠道取得下列安装介质。示例中使用占位地址，访问凭证由交付方提供。

```bash
sftp <delivery-user>@<delivery-host>
sftp> cd <delivery-directory>
sftp> mget docker-28.5.2.tgz docker-compose-linux-aarch64 images-1.16.1-arm.tar.gz agent-studio.tar.gz langgenius-openai_api_compatible_0.0.64-offline.difypkg
```

### 交付物清单

| 文件名 | 说明 |
|--------|------|
| `docker-28.5.2.tgz` | Docker Engine 离线二进制包（ARM64） |
| `docker-compose-linux-aarch64` | Docker Compose 插件二进制（ARM64） |
| `images-1.16.1-arm.tar.gz` | 全量 Docker 镜像包（ARM64） |
| `agent-studio.tar.gz` | 安装文件（含 docker-compose、envs、nginx、ssrf_proxy 等配置） |
| `langgenius-openai_api_compatible_0.0.64-offline.difypkg` | OpenAI API Compatible 模型供应商插件离线安装包 |

---

## 目录

1. [环境要求](#1-环境要求)
2. [Docker 环境部署](#2-docker-环境部署)
3. [镜像包导入](#3-镜像包导入)
4. [安装文件解压缩](#4-安装文件解压缩)
5. [环境变量修改](#5-环境变量修改)
6. [服务启动](#6-服务启动)
7. [服务验证](#7-服务验证)
8. [安装本地集成包](#8-安装本地集成包)
9. [常见问题](#9-常见问题)

---

## 1. 环境要求

### 1.1 硬件要求

| 项目 | 最低配置 | 推荐配置 |
|------|---------|---------|
| CPU | 12 核 ARM64 | 32 核 ARM64 |
| 内存 | 16 GB | 64 GB |
| 磁盘 | 500 GB | 4 TB（SSD） |
| 网络 | 单机部署，无需外网 | — |

### 1.2 操作系统要求

- 支持 ARM64 架构的 Linux 发行版：
  - 麒麟 V10 (aarch64)
  - 统信 UOS (aarch64)
  - Ubuntu 22.04 / 24.04 (aarch64)
  - CentOS 7 / RHEL 8+ (aarch64)
  - openEuler (aarch64)
- 内核版本 ≥ 4.18
- `iptables` / `ip6tables` 可用

### 1.3 端口要求

确保以下端口未被占用：

| 端口 | 服务 | 说明 |
|------|------|------|
| 80 | nginx | Web 入口（HTTP） |
| 443 | nginx | Web 入口（HTTPS，可选） |
| 5003 | plugin_daemon | 插件调试端口 |

---

## 2. Docker 环境部署

### 2.1 检查 Docker 是否已安装

```bash
docker --version
docker compose version
```

如已安装 Docker Engine ≥ 24.0 且 Docker Compose ≥ v2.24.0，可跳至[第 3 节](#3-镜像包导入)。

### 2.2 离线安装 Docker Engine

使用交付的二进制包 `docker-28.5.2.tgz` 进行安装：

```bash
# 将安装包上传至目标服务器（假设存放于 /home/module/agent-studio）
cd /home/module/agent-studio

# 解压 Docker 二进制包
tar -xzf docker-28.5.2.tgz

# 将 Docker 相关二进制文件复制到系统路径
sudo cp docker/* /usr/bin/

# 创建 Docker 用户组（如不存在）
sudo groupadd -f docker

# 将当前用户加入 docker 组（免 sudo 调用 docker）
sudo usermod -aG docker $USER

# 创建 systemd 服务文件
sudo tee /etc/systemd/system/docker.service > /dev/null <<'EOF'
[Unit]
Description=Docker Application Container Engine
Documentation=https://docs.docker.com
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
ExecStart=/usr/bin/dockerd
ExecReload=/bin/kill -s HUP $MAINPID
Restart=always
RestartSec=5
LimitNOFILE=infinity
LimitNPROC=infinity

[Install]
WantedBy=multi-user.target
EOF

# 重新加载 systemd 配置
sudo systemctl daemon-reload

# 设置开机自启并启动 Docker
sudo systemctl enable docker
sudo systemctl start docker
```

> **说明**：`docker-28.5.2.tgz` 解压后包含 `docker`、`dockerd`、`docker-proxy`、`containerd`、`containerd-shim-runc-v2`、`runc`、`ctr` 等二进制文件，全部复制到 `/usr/bin/` 即可。

### 2.3 配置 Docker

```bash
# 创建 Docker 配置目录
sudo mkdir -p /etc/docker

# 配置日志限制与存储驱动
sudo tee /etc/docker/daemon.json > /dev/null <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "100m",
    "max-file": "3"
  },
  "storage-driver": "overlay2",
  "live-restore": true
}
EOF

# 重启 Docker 使配置生效
sudo systemctl restart docker

# 验证
sudo docker info
```

### 2.4 安装 Docker Compose 插件

使用交付的二进制文件 `docker-compose-linux-aarch64` 进行安装：

```bash
# 创建 Docker CLI 插件目录
sudo mkdir -p /usr/libexec/docker/cli-plugins

# 复制 Compose 二进制并重命名
sudo cp docker-compose-linux-aarch64 /usr/libexec/docker/cli-plugins/docker-compose

# 赋予执行权限
sudo chmod +x /usr/libexec/docker/cli-plugins/docker-compose

# 验证安装
docker compose version
# 预期输出: Docker Compose version v2.x.x
```

### 2.5 验证 Docker 环境

```bash
# 确认 Docker 服务运行中
sudo systemctl status docker

# 确认 Docker 版本
docker --version
# 预期输出: Docker version 28.5.2

# 确认 Compose 版本
docker compose version
# 预期输出: Docker Compose version v2.x.x

# 确认架构
docker info | grep -i "Architecture"
# 应输出: aarch64
```

---

## 3. 镜像包导入

### 3.1 上传镜像包

将 `images-1.16.1-arm.tar.gz` 上传至目标服务器：

```bash
# 假设上传至 /home/module/agent-studio
mkdir -p /home/module/agent-studio
cp images-1.16.1-arm.tar.gz /home/module/agent-studio/
```

### 3.2 导入镜像

```bash
cd /home/module/agent-studio

# 导入全量镜像（可能需要数分钟至数十分钟，取决于磁盘速度）
docker load -i images-1.16.1-arm.tar.gz
```

### 3.3 验证镜像

```bash
# 查看已导入的镜像列表
docker images | grep -E "dify|langgenius|nginx|postgres|redis|squid|busybox|weaviate"

# 预期输出应包含以下镜像（版本号以实际交付为准）：
# langgenius/dify-api:1.16.1-fix
# langgenius/dify-web:1.16.1-fix
# langgenius/dify-agent-backend:1.16.1-fix
# langgenius/dify-agent-local-sandbox:1.16.1-fix
# langgenius/dify-sandbox:0.2.15
# langgenius/dify-plugin-daemon:0.6.3-local
# postgres:15-alpine
# redis:6-alpine
# nginx:latest
# ubuntu/squid:latest
# busybox:latest
# semitechnologies/weaviate:1.27.0
```

> **注意**：确保所有镜像的 ARCH 列显示为 `arm64` 或 `aarch64`。如发现 `amd64` 镜像，说明镜像包不匹配，请重新获取 ARM 版本。

---

## 4. 安装文件解压缩

### 4.1 解压安装包

```bash
cd /home/module/agent-studio

# 解压安装文件
tar -xzf agent-studio.tar.gz
```

### 4.2 查看目录结构

```bash
ls -la docker/
```

预期目录结构：

```
docker/
├── docker-compose.yaml          # 主编排文件
├── .env                         # 核心环境变量
├── envs/                        # 分层环境变量配置
│   ├── core-services/           #   核心服务（api、worker、web、sandbox 等）
│   ├── databases/               #   数据库（PostgreSQL、MySQL、Redis）
│   ├── vectorstores/            #   向量数据库（Weaviate、Qdrant、Milvus 等）
│   ├── infrastructure/          #   基础设施（Nginx、SSRF Proxy、Certbot 等）
│   ├── security.env             #   安全配置
│   └── staffos.env              #   企业定制配置
├── nginx/                       # Nginx 配置
│   ├── nginx.conf.template
│   ├── proxy.conf.template
│   ├── https.conf.template
│   ├── conf.d/
│   ├── ssl/
│   └── docker-entrypoint.sh
├── ssrf_proxy/                  # SSRF 代理配置
│   ├── squid.conf.template
│   ├── squid-agent.conf.template
│   ├── squid-common.conf.template
│   ├── docker-entrypoint.sh
│   └── docker-agent-entrypoint.sh
├── certbot/                     # SSL 证书工具
├── volumes/                     # 数据持久化目录
│   ├── app/storage/
│   ├── db/data/
│   ├── redis/data/
│   └── ...
└── README.md
```

### 4.3 确认数据目录

```bash
# 确保 volumes 目录存在且权限正确
cd docker
mkdir -p volumes/app/storage volumes/db/data volumes/redis/data \
         volumes/sandbox/dependencies volumes/sandbox/conf \
         volumes/plugin_daemon volumes/certbot/conf volumes/certbot/www
```

---

## 5. 环境变量修改

### 5.1 编辑主配置文件

```bash
cd /home/module/agent-studio/docker
vi .env
```

### 5.2 必须修改的变量

以下变量**必须**根据实际部署环境修改：

```bash
# ──────────────────────────────────────
# 1. 外部访问地址
# ──────────────────────────────────────
# 将 <服务器IP> 替换为实际服务器的 IP 地址或域名
CONSOLE_API_URL=http://<服务器IP>
CONSOLE_WEB_URL=http://<服务器IP>
SERVICE_API_URL=http://<服务器IP>
APP_API_URL=http://<服务器IP>
APP_WEB_URL=http://<服务器IP>
TRIGGER_URL=http://<服务器IP>
FILES_URL=http://<服务器IP>
# 内部文件 URL，默认使用 api 容器内部地址，一般不需要修改
INTERNAL_FILES_URL=
# Web 服务端内部调用 API 的地址（容器间通信，一般不需要修改）
SERVER_CONSOLE_API_URL=http://api:5001
# WebSocket 地址
NEXT_PUBLIC_SOCKET_URL=ws://<服务器IP>

# ──────────────────────────────────────
# 2. 安全密钥
# ──────────────────────────────────────
# 留空则首次启动自动生成，生成后存储在 volumes/app/storage/ 目录下
# 生产环境建议手动设置一个强密钥：
SECRET_KEY=<请替换为一个随机字符串>
# 首次登录的管理员密码
INIT_PASSWORD=<请设置管理员初始密码>

# ──────────────────────────────────────
# 3. 数据库密码
# ──────────────────────────────────────
DB_PASSWORD=<请修改为强密码>
REDIS_PASSWORD=<请修改为强密码>

# ──────────────────────────────────────
# 4. Agent 安全密钥（生产环境必须修改）
# ──────────────────────────────────────
# 生成命令: python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
DIFY_AGENT_API_TOKEN=<请替换为随机字符串>
DIFY_AGENT_SERVER_SECRET_KEY=<请替换为随机字符串>

# ──────────────────────────────────────
# 5. Plugin Daemon 密钥
# ──────────────────────────────────────
# 生成命令: python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
PLUGIN_DAEMON_KEY=<请替换为随机字符串>
PLUGIN_DIFY_INNER_API_KEY=<请替换为随机字符串>
```

### 5.3 离线环境专用配置

在 `.env` 中追加或修改以下变量，确保离线环境下不会尝试外呼：

```bash
# ──────────────────────────────────────
# 离线环境：关闭遥测与外呼
# ──────────────────────────────────────
DISABLE_TELEMETRY=true
DO_NOT_TRACK=true
CHECK_UPDATE_URL=
SENTRY_DSN=
API_SENTRY_DSN=
WEB_SENTRY_DSN=
AMPLITUDE_API_KEY=
COOKIEYES_SITE_KEY=
TURNSTILE_SITE_KEY=
ZENDESK_WIDGET_KEY=

# 关闭社区入口（内网不可达）
SHOW_DOC_LINKS=false
SHOW_COMMUNITY_LINKS=false

# 关闭第三方 OAuth（内网不可达）
ENABLE_SOCIAL_OAUTH_LOGIN=false

# 关闭注册
ALLOW_REGISTER=false

# 关闭市场入口
MARKETPLACE_ENABLED=false
```

### 5.4 企业定制配置（可选）

编辑 `envs/staffos.env`：

```bash
vi envs/staffos.env
```

关键配置项：

```bash
# 品牌标识
STAFFOS_BRANDING_ENABLED=true
STAFFOS_BRANDING_APPLICATION_TITLE=智能体平台
BRAND_NAME=AgentStudio

# 品牌词替换（简体中文）
BRAND_NAME_ZH_HANS=智能体平台

# 企业扩展层
STAFFOS_EXTENSION_ENABLED=true

# SSO 单点登录（如需要）
STAFFOS_SSO_ENABLED=false
# 如启用 SSO，填写以下配置：
# STAFFOS_SSO_GATEWAY_URL=https://<SSO网关地址>
# STAFFOS_SSO_CLIENT_ID=<客户端ID>
# STAFFOS_SSO_CLIENT_SECRET=<客户端密钥>

# 文档链接（内网文档站地址，留空则隐藏）
DOC_BASE_URL=
SHOW_DOC_LINKS=false
SHOW_COMMUNITY_LINKS=false
```

### 5.5 Agent 离线依赖配置（可选）

编辑 `envs/core-services/local-sandbox.env`，配置 Agent 沙箱的离线依赖策略：

```bash
vi envs/core-services/local-sandbox.env
```

在完全断网环境下，取消以下注释：

```bash
# 禁止 uv 联网下载，强制使用镜像内置依赖
UV_OFFLINE=1
UV_PYTHON_DOWNLOADS=never

# 镜像已内置 wheelhouse，pip 与 uv 会自动查找
# 如需挂载额外的离线包目录：
# SHELLCTL_LANDLOCK_RO_PATHS=/usr,/bin,/sbin,/lib,/lib64,/etc,/proc,/opt/dify-agent-tools,/opt/homebrew,/snap,/opt/offline-packages
# PIP_FIND_LINKS=/opt/offline-packages
# UV_FIND_LINKS=/opt/offline-packages
```

同时在 `.env` 中设置：

```bash
# 告知 Agent 沙箱依赖已预装，不要尝试联网安装
DIFY_AGENT_SANDBOX_OFFLINE_DEPENDENCIES=true
```

### 5.6 Nginx 端口配置（可选）

如需修改对外端口：

```bash
# .env 中修改
EXPOSE_NGINX_PORT=80        # 对外 HTTP 端口
EXPOSE_NGINX_SSL_PORT=443  # 对外 HTTPS 端口

# 如需启用 HTTPS
NGINX_HTTPS_ENABLED=true
# 并将 SSL 证书放置于 nginx/ssl/ 目录下
# NGINX_SSL_CERT_FILENAME=your-cert.crt
# NGINX_SSL_CERT_KEY_FILENAME=your-key.key
```

### 5.7 向量数据库选择（可选）

默认使用 Weaviate。如需切换，修改 `.env`：

```bash
# 可选值: weaviate, qdrant, milvus, pgvector, elasticsearch, opensearch, chroma 等
VECTOR_STORE=weaviate

# COMPOSE_PROFILES 会根据 VECTOR_STORE 自动选择对应服务
# 无需手动修改，默认值为:
# COMPOSE_PROFILES=${VECTOR_STORE:-weaviate},${DB_TYPE:-postgresql},collaboration
```

### 5.8 生成随机密钥的快捷命令

```bash
# 一键生成所有需要的随机密钥
python3 -c '
import secrets
print(f"SECRET_KEY={secrets.token_urlsafe(42)}")
print(f"DIFY_AGENT_API_TOKEN={secrets.token_urlsafe(32)}")
print(f"DIFY_AGENT_SERVER_SECRET_KEY={secrets.token_urlsafe(32)}")
print(f"PLUGIN_DAEMON_KEY={secrets.token_urlsafe(32)}")
print(f"PLUGIN_DIFY_INNER_API_KEY={secrets.token_urlsafe(32)}")
'

# 或使用 openssl
openssl rand -base64 42  # SECRET_KEY
openssl rand -base64 32  # 其他密钥
```

---

## 6. 服务启动

### 6.1 启动前检查

```bash
cd /home/module/agent-studio/docker

# 检查 .env 文件是否已正确修改
grep -E "^(CONSOLE_API_URL|SECRET_KEY|DB_PASSWORD|REDIS_PASSWORD)" .env

# 检查 Docker 服务正常
sudo systemctl status docker

# 检查镜像已加载
docker images | grep dify

# 检查端口未被占用
ss -tlnp | grep -E ':(80|443|5003)\s'
```

### 6.2 启动服务

```bash
cd /home/module/agent-studio/docker

# 启动全部服务（后台运行）
docker compose up -d
```

### 6.3 查看启动状态

```bash
# 查看所有服务状态
docker compose ps

# 预期输出：所有服务状态为 Up 或 healthy
# 关键服务列表：
#   - nginx              (Web 入口)
#   - api                (后端 API)
#   - worker             (Celery Worker)
#   - worker_beat        (定时任务)
#   - web                (前端)
#   - db_postgres        (PostgreSQL)
#   - redis              (Redis)
#   - sandbox            (代码沙箱)
#   - plugin_daemon      (插件守护进程)
#   - agent_backend      (Agent 后端)
#   - local_sandbox      (Agent 本地沙箱)
#   - ssrf_proxy          (SSRF 代理)
#   - agent_ssrf_proxy   (Agent SSRF 代理)
#   - weaviate           (向量数据库)
#   - init_permissions   (初始化权限，执行后退出)
```

### 6.4 查看服务日志

```bash
# 查看全部服务日志
docker compose logs -f

# 查看指定服务日志
docker compose logs -f api
docker compose logs -f web
docker compose logs -f nginx
docker compose logs -f agent_backend

# 查看最近 100 行日志
docker compose logs --tail 100 api
```

### 6.5 启动顺序说明

服务启动有依赖关系，Docker Compose 会自动按以下顺序启动：

```
1. init_permissions  →  初始化存储目录权限
2. db_postgres        →  数据库就绪
3. redis              →  缓存就绪
4. local_sandbox      →  Agent 沙箱就绪
5. plugin_daemon      →  插件守护进程就绪
6. agent_backend      →  Agent 后端就绪
7. api                →  后端 API 就绪（依赖上述全部服务）
8. worker / worker_beat →  异步任务就绪
9. ssrf_proxy / agent_ssrf_proxy →  代理就绪
10. sandbox           →  代码沙箱就绪
11. web               →  前端就绪
12. nginx             →  入口网关就绪
13. weaviate          →  向量数据库就绪
```

### 6.6 数据库迁移

首次启动时，API 服务会自动执行数据库迁移（`MIGRATION_ENABLED=true`）。查看迁移日志：

```bash
docker compose logs api | grep -i "migration"
```

迁移完成后，API 服务会正常启动。如迁移失败，请查看完整日志排查。

---

## 7. 服务验证

### 7.1 健康检查

```bash
# 检查 API 健康状态
curl -s http://localhost/health
# 预期输出: {"status": "ok"}

# 或通过容器内部检查
docker compose exec api curl -s http://localhost:5001/health
```

### 7.2 访问 Web 控制台

在浏览器中打开：

```
http://<服务器IP>
```

- 首次访问会跳转到登录页面
- 使用 `.env` 中设置的 `INIT_PASSWORD` 或注册管理员账号

### 7.3 服务连通性检查

```bash
# 检查 Nginx 代理
curl -I http://localhost

# 检查 API 服务
docker compose exec api curl -s http://localhost:5001/health

# 检查 PostgreSQL
docker compose exec db_postgres pg_isready -U postgres

# 检查 Redis
docker compose exec redis redis-cli -a "$REDIS_PASSWORD" ping
# 预期输出: PONG

# 检查 Agent Backend
docker compose exec agent_backend curl -s http://localhost:5050/health

# 检查 Weaviate
docker compose exec weaviate curl -s http://localhost:8080/v1/.well-known/ready
```

### 7.4 完整服务状态确认

```bash
# 输出所有服务状态表格
docker compose ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}"
```

所有服务状态应为 `Up`，关键服务（api、db_postgres、redis）应显示 `healthy`。

---

## 8. 安装本地集成包

在离线环境中，无法通过插件市场在线安装模型供应商插件。需使用交付的离线插件包 `langgenius-openai_api_compatible_0.0.64-offline.difypkg` 手动安装。

### 8.1 前置条件

- 所有服务已正常启动（参考[第 6 节](#6-服务启动)）
- 已通过 Web 控制台完成管理员账号初始化
- 已将离线插件包上传至目标服务器

```bash
# 确认插件包已上传
ls -la /home/module/agent-studio/langgenius-openai_api_compatible_0.0.64-offline.difypkg
```

### 8.2 通过 Web 控制台安装

1. 在浏览器中打开 `http://<服务器IP>`，使用管理员账号登录。
2. 进入 **集成** 页面。
3. 点击 **安装** → **本地集成包**。
4. 选择上传的 `langgenius-openai_api_compatible_0.0.64-offline.difypkg` 文件。
5. 确认安装，等待插件加载完成。

> **提示**：插件安装完成后，会在插件列表中显示为「OpenAI API Compatible」。

### 8.3 通过命令行安装（可选）

如无法通过 Web 控制台上传（如文件过大），可通过 `docker cp` 将插件包放入 plugin_daemon 容器后调用安装接口：

```bash
cd /home/module/agent-studio/docker

# 获取 plugin_daemon 容器名
PLUGIN_DAEMON_CONTAINER=$(docker compose ps -q plugin_daemon)

# 将离线插件包复制到 plugin_daemon 容器内
docker cp langgenius-openai_api_compatible_0.0.64-offline.difypkg \
  ${PLUGIN_DAEMON_CONTAINER}:/tmp/plugin.difypkg

# 获取 PLUGIN_DAEMON_KEY
PLUGIN_DAEMON_KEY=$(grep PLUGIN_DAEMON_KEY .env | cut -d= -f2)

# 调用 plugin_daemon 安装接口
docker compose exec plugin_daemon curl -s -X POST \
  "http://localhost:5002/workspaces/install/plugin" \
  -H "Authorization: Bearer ${PLUGIN_DAEMON_KEY}" \
  -F "file=@/tmp/plugin.difypkg"

# 预期返回 JSON，包含 plugin_id、tenant_id 等字段
```

### 8.4 验证插件安装

```bash
# 列出已安装插件
docker compose exec plugin_daemon curl -s \
  "http://localhost:5002/workspaces/plugins?page=1&page_size=20" \
  -H "Authorization: Bearer ${PLUGIN_DAEMON_KEY}"

# 预期返回中应包含 openai_api_compatible 插件信息
```

或通过 Web 控制台 → **插件** 页面确认「OpenAI API Compatible」已安装且状态为「已启用」。

### 8.5 配置模型供应商

插件安装完成后，需在 Web 控制台中配置模型供应商：

1. 进入 **设置** → **模型供应商** 页面。
2. 找到 **OpenAI API Compatible**，点击 **设置**。
3. 填写以下信息：
   - **模型名称**：如 `qwen-plus` 等（取决于实际模型后端）
   - **API 端点**：如 `http://<模型服务IP>:8080/v1`（内网模型服务地址）
   - **API Key**：模型服务对应的 API Key
4. 保存后可在 **模型** 页面验证模型连通性。

> **注意**：离线环境下，API 端点应填写内网可达的模型服务地址，不可使用公网地址。

---

## 9. 常见问题

### 9.1 镜像架构不匹配

**现象**：容器启动报错 `exec format error` 或 `no matching manifest`

**解决**：

```bash
# 检查镜像架构
docker inspect --format='{{.Architecture}}' <镜像名>
# 应输出: arm64

# 如发现 amd64 镜像，需重新导入正确的 ARM 镜像包
```

### 9.2 权限不足

**现象**：`init_permissions` 容器报 `chown` 失败

**解决**：

```bash
# 手动修改存储目录权限
sudo chown -R 1001:1001 volumes/app/storage
```

### 9.3 数据库连接失败

**现象**：API 服务日志报 `could not connect to server: db_postgres`

**解决**：

```bash
# 1. 确认 PostgreSQL 已启动
docker compose ps db_postgres

# 2. 确认密码一致
grep DB_PASSWORD .env
docker compose exec db_postgres psql -U postgres -W

# 3. 如需重置，删除数据卷后重新启动
docker compose down
sudo rm -rf volumes/db/data/*
docker compose up -d
```

### 9.4 Nginx 502 Bad Gateway

**现象**：访问 Web 页面返回 502

**解决**：

```bash
# 检查 API 是否已启动
docker compose ps api

# 检查 API 健康状态
docker compose exec api curl -s http://localhost:5001/health

# 如 API 未就绪，查看日志排查
docker compose logs api --tail 50
```

### 9.5 Weaviate 连接失败

**现象**：知识库创建失败，日志报 Weaviate 连接超时

**解决**：

```bash
# 确认 Weaviate 已启动
docker compose ps weaviate

# 检查 Weaviate 健康
docker compose exec weaviate curl -s http://localhost:8080/v1/.well-known/ready

# 确认配置中的 API Key 一致
grep WEAVIATE_API_KEY .env
```

### 9.6 磁盘空间不足

**现象**：容器启动失败，日志报 `no space left on device`

**解决**：

```bash
# 清理 Docker 无用镜像和容器
docker system prune -a --volumes
# 注意：此命令会删除未使用的镜像，仅在确认安全后执行

# 检查磁盘空间
df -h
```

### 9.7 端口被占用

**现象**：Nginx 或其他服务启动报 `bind: address already in use`

**解决**：

```bash
# 查找占用端口的进程
ss -tlnp | grep :80

# 方式一：停止占用端口的进程
sudo systemctl stop <进程名>

# 方式二：修改 .env 中的端口
EXPOSE_NGINX_PORT=8080
```

### 9.8 Agent Backend 启动失败

**现象**：`agent_backend` 容器不断重启

**解决**：

```bash
# 检查依赖服务状态
docker compose ps redis plugin_daemon local_sandbox

# 查看 Agent Backend 日志
docker compose logs agent_backend --tail 50

# 常见原因：
# 1. Redis 未就绪 → 等待 Redis 启动后重启
# 2. Plugin Daemon 未就绪 → 等待 Plugin Daemon 启动后重启
# 3. 密钥不匹配 → 检查 .env 中的密钥配置
```

### 9.9 完全重置

如需要完全重置（**会丢失所有数据**）：

```bash
cd /home/module/agent-studio/docker

# 停止并删除容器
docker compose down -v

# 清理数据卷
sudo rm -rf volumes/db/data/*
sudo rm -rf volumes/redis/data/*
sudo rm -rf volumes/app/storage/*
sudo rm -rf volumes/plugin_daemon/*
sudo rm -rf volumes/weaviate/*

# 重新启动
docker compose up -d
```

---

## 附录 A：完整服务清单

| 服务名 | 镜像 | 端口 | 说明 |
|--------|------|------|------|
| `init_permissions` | `busybox:latest` | — | 初始化权限（一次性） |
| `api` | `langgenius/dify-api:1.16.1-fix` | 5001 | 后端 API 服务 |
| `api_websocket` | `langgenius/dify-api:1.16.1-fix` | 5001 | WebSocket 服务（协作模式） |
| `worker` | `langgenius/dify-api:1.16.1-fix` | — | Celery 异步任务 |
| `worker_beat` | `langgenius/dify-api:1.16.1-fix` | — | Celery 定时任务 |
| `web` | `langgenius/dify-web:1.16.1-fix` | 3000 | 前端应用 |
| `db_postgres` | `postgres:15-alpine` | 5432 | PostgreSQL 数据库 |
| `redis` | `redis:6-alpine` | 6379 | Redis 缓存 |
| `sandbox` | `langgenius/dify-sandbox:0.2.15` | 8194 | 代码执行沙箱 |
| `plugin_daemon` | `langgenius/dify-plugin-daemon:0.6.3-local` | 5002 | 插件守护进程 |
| `agent_backend` | `langgenius/dify-agent-backend:1.16.1-fix` | 5050 | Agent 后端 |
| `local_sandbox` | `langgenius/dify-agent-local-sandbox:1.16.1-fix` | 5004 | Agent 本地沙箱 |
| `ssrf_proxy` | `ubuntu/squid:latest` | 3128 | SSRF 代理 |
| `agent_ssrf_proxy` | `ubuntu/squid:latest` | 3128 | Agent SSRF 代理 |
| `nginx` | `nginx:latest` | 80/443 | 反向代理入口 |
| `weaviate` | `semitechnologies/weaviate:1.27.0` | 8080 | 向量数据库 |

## 附录 B：关键环境变量速查表

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `CONSOLE_API_URL` | （空） | 控制台 API 地址（需设置为实际 IP） |
| `CONSOLE_WEB_URL` | （空） | 控制台 Web 地址 |
| `SECRET_KEY` | （空，自动生成） | 会话签名密钥 |
| `INIT_PASSWORD` | （空） | 管理员初始密码 |
| `DB_PASSWORD` | `difyai123456` | PostgreSQL 密码 |
| `REDIS_PASSWORD` | `difyai123456` | Redis 密码 |
| `VECTOR_STORE` | `weaviate` | 向量数据库类型 |
| `DB_TYPE` | `postgresql` | 数据库类型 |
| `EXPOSE_NGINX_PORT` | `80` | Nginx HTTP 端口 |
| `COMPOSE_PROFILES` | `weaviate,postgresql,collaboration` | 启用的服务组合 |
| `DISABLE_TELEMETRY` | `true` | 关闭遥测（离线必设） |
| `DO_NOT_TRACK` | `true` | 通用 do-not-track |
| `MARKETPLACE_ENABLED` | `false` | 关闭插件市场 |
| `STAFFOS_BRANDING_ENABLED` | `true` | 企业品牌标识 |
| `STAFFOS_EXTENSION_ENABLED` | `true` | 企业扩展层 |
| `DIFY_AGENT_API_TOKEN` | （开发默认值） | Agent API 令牌（生产必须修改） |
| `DIFY_AGENT_SERVER_SECRET_KEY` | （开发默认值） | Agent JWE 密钥（生产必须修改） |
| `DIFY_AGENT_SANDBOX_OFFLINE_DEPENDENCIES` | `false` | Agent 离线依赖模式 |

---

> **文档版本**：v1.1
> **最后更新**：2026-08-25
> **适用版本**：AgentStudio 1.16.1 ARM64
