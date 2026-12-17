# StaffOS Platform 单点登录与统一门户集成指南

本文档说明如何将 AgentStudio 接入 **StaffOS Platform**（`platform-gateway` + `platform-auth` + `platform-iam` + `platform-portal`），实现：

1. **同源免密单点登录与会话绑定**：复用浏览器持有的 StaffOS 网关 BFF Cookie（`STAFFOS_SID`），经服务端调用 `GET /auth/me` 完成身份校验、自动建号（`account_integrates(provider="staffos", open_id=<userId>)`）、工作空间角色双向同步（`admin` / `editor`）以及退出联动（`POST /auth/logout`）。
2. **资源级授权与目录复用**：复用现有 `staffos_resource_grants` 与应用发布页访问控制（`staffos.portal_access.webapp`），通过 StaffOS IAM 的 `/api/iam/orgs/tree` 与 `/api/iam/users` 为应用、智能体、技能与知识库按 StaffOS 人员与组织（含下级）授权，并以 StaffOS 角色里的 `agentstudio:agent:*` 语义码为智能体动作上限。
3. **声明式 Manifest 与 Nacos 自动发现**：暴露 `GET /.well-known/staffos-manifest.yaml`（附 `X-Manifest-Sha256` 响应头），提供离线静态清单 `docker/staffos-manifest.yaml`，并支持可选 Nacos 2.5 强制鉴权自动注册与心跳保活。
4. **同源门户 iframe 嵌入与 Bridge 联动**：适配 StaffOS 门户的 52px 顶栏布局（默认保留 AgentStudio 左侧主导航，仅隐藏编辑器左下角重复账号入口），实现 `staffos-platform-portal-v1` 同源 `postMessage` 协议（主题同步、路由同步、会话失效联动），并在 Nginx 层兼容网关 `StripPrefix=2`。

---

## 1. 架构与请求链路

```text
浏览器（统一访问 http://<gateway>:20000）
  ├─ /                       -> platform-portal（顶部产品栏 + iframe 容器）
  ├─ /auth/{login,me,logout} -> platform-gateway 内置 BFF（STAFFOS_SID + Redis 会话）
  ├─ /apps/agentstudio/**    -> platform-gateway（鉴权 + StripPrefix=2）
  │                              -> agentstudio-nginx:80
  │                                  ├─ /console/api, /api, /v1, /files -> api:5001
  │                                  └─ / (rewrite -> /apps/agentstudio/...) -> web:3000
  └─ /api/agentstudio/**     -> platform-gateway（鉴权 + StripPrefix=2）
                                 -> agentstudio-api:5001（或 lb://agentstudio-api）

agentstudio-api:5001（仅 api 与 nginx 加入 platform_net）
  ├─ GET  http://platform-gateway:20000/auth/me          (Cookie: STAFFOS_SID=...)
  ├─ POST http://platform-gateway:20000/auth/logout      (Cookie: STAFFOS_SID=...)
  ├─ GET  http://platform-gateway:20000/api/iam/orgs/tree
  ├─ GET  http://platform-gateway:20000/api/iam/users
  ├─ GET  /.well-known/staffos-manifest.yaml             <- platform-iam 定时拉取
  └─ POST/PUT nacos:8848/nacos/v1/ns/instance[/beat]     <- 可选 Nacos 自动注册
```

### 从原门户切换

- Studio 使用 `STAFFOS_PLATFORM_ENABLED=true` 和 `RBAC_ENABLED=false` 接入 StaffOS Platform。保持与网关同源。
- 已通过 StaffOS 登录的用户继续按 StaffOS IAM ID 找回原账号。原门户账号、应用及运行历史保留。切换身份源时，按经审核的账号映射迁移归属。
- 旧门户与 StaffOS 的人员、组织 ID 分属不同身份源。迁移会保留旧授权记录。如果数据库曾绑定旧门户账号，已有授权无法判断来源，需要在 StaffOS 目录中重新确认后授予。指定人员访问的 WebApp 在授权确认前继续限制访问。
- 初始化时创建的本地管理员仍可通过 `/signin?local=1` 登录。

升级时请同时构建 API、Worker、Web 和 Agent Backend。部署配置使用 `STAFFOS_*`，门户相关变量统一使用 `STAFFOS_PLATFORM_*`。

- **已有数据库**：升级前在 `docker/envs/staffos.env` 中将 `STAFFOS_DB_NAMESPACE` 设为原表名前缀。例如原表是 `previous_managed_sessions`，则填 `previous`。API、Worker、Worker Beat 和数据库迁移命令必须使用同一个值。升级沿用已有表、索引、令牌和 Alembic 修订号。新安装默认使用 `staffos` 前缀。
- **已有资源迁移包**：如需导入旧包，在 `docker/envs/staffos.env` 中将 `STAFFOS_LEGACY_MIGRATION_PACKAGE_FORMAT` 设为旧包 `manifest.json` 里的 `format` 原值。新导出的包使用 `staffos-resource-migration`。
- **已有沙箱**：在 `docker/.env` 中将 `STAFFOS_SANDBOX_LEGACY_OWNER_LABEL` 设为原容器的所有权标签键，保留原 `STAFFOS_SANDBOX_NETWORK`、`STAFFOS_SANDBOX_EXTRA_NETWORK`、网关状态和快照卷。重启网关后，原容器和工作卷可继续使用。

---

## 2. 权限与角色映射

### 2.1 工作空间角色

| StaffOS 身份条件 | AgentStudio 工作空间角色 | 说明 |
|---|---|---|
| `superAdmin == true` 或角色包含 `ROLE_SUPER_ADMIN` | `admin` | 自动补齐 `agentstudio:workspace:admin` 与全部 `agentstudio:agent:*` 功能码 |
| `permissions` 包含 `agentstudio:workspace:admin`（或自定义 `<productKey>:workspace:admin`） | `admin` | 每次刷新缓存时双向同步；工作空间 `owner` 永不降级 |
| 其他拥有本产品访问权限的 StaffOS 用户 | `editor` | 可按资源归属及资源级授权访问应用、智能体、技能与知识库 |

### 2.2 产品准入校验

仅当 `GET /auth/me` 返回满足以下任一条件时放行：
- `superAdmin == true`（或角色含 `ROLE_SUPER_ADMIN`）；
- `products[]` 中包含 `productKey == STAFFOS_PLATFORM_PRODUCT_KEY`；
- `permissions[]` 中包含以 `<STAFFOS_PLATFORM_PRODUCT_KEY>:` 开头的权限码。

### 2.3 组织路径与目录选人说明

- StaffOS 的 `iam_org.orgPath` 为斜杠路径（如 `/1/100/105/`），适配器自动转换为点分路径 `1.100.105.` 复用 `staffos_resource_grants` 的子树匹配能力。
- 普通成员若未授予 StaffOS 的 `iam:org:list` / `iam:user:list`，身份校验自动退化为使用 `/auth/me` 返回的 `primaryOrgId`，不影响正常登录与使用；需要打开资源授权选人器浏览全量组织与用户时，需在 StaffOS 角色中授予 `iam:org:list` 与 `iam:user:list`（平台超级管理员默认具备）。
- Manifest 中所有 `agentstudio:*` 按钮权限**不填写 `url`**，避免 `platform-gateway` 的粗粒度 `PlatformRbacAuthorizationFilter` 误拦截 `/console/api/**`；所有语义码仍会入库 `iam_resource` 并通过 `/auth/me` 下发，由 AgentStudio 细粒度守卫执行判定。

---

## 3. 关键配置项

在 `docker/.env` 中配置以下变量（完整注释见 `docker/.env.staffos` 与 `docker/envs/staffos.env.example`）：

| 变量 | 推荐值 | 说明 |
|---|---|---|
| `STAFFOS_PLATFORM_ENABLED` | `true` | 开启 StaffOS 单点与门户集成，要求 `RBAC_ENABLED=false` |
| `STAFFOS_PLATFORM_GATEWAY_URL` | `http://platform-gateway:20000` | API 服务端直连 StaffOS 网关的根地址（绝不从 Host 头推导） |
| `STAFFOS_PLATFORM_PRODUCT_KEY` | `agentstudio` | 与 Manifest `product.key` 一致 |
| `STAFFOS_PLATFORM_TENANT_ID` | 部署方的 IAM 租户 ID | 可选。配置后，Studio 只接受该租户的门户会话 |
| `STAFFOS_PLATFORM_PORTAL_LOGIN_URL` | `/auth/login` | 同源 StaffOS 登录地址；会话缺失/失效时触发 `SESSION_EXPIRED` 桥接消息并跳转 |
| `STAFFOS_PLATFORM_FRONTEND_URI` | `http://agentstudio-nginx:80` | 写入 `/.well-known/staffos-manifest.yaml` 的前端上游 |
| `STAFFOS_PLATFORM_BACKEND_URI` | 留空或 `http://agentstudio-api:5001` | 留空时开启 Nacos 自动输出 `lb://<NACOS_SERVICE_NAME>`，否则为 `http://api:5001` |
| `NEXT_PUBLIC_BASE_PATH` | `/apps/agentstudio` | 与网关挂载路径 `/apps/<productKey>` 一致；容器启动时由 `stamp-basepath.js` 盖章 |
| `CONSOLE_WEB_URL` / `CONSOLE_API_URL` / `APP_WEB_URL` / `APP_API_URL` / `SERVICE_API_URL` / `FILES_URL` | `http://<网关IP>:20000/apps/agentstudio` | 对外同源访问前缀 |
| `ALLOW_EMBED` | `true` | 允许 StaffOS 门户 iframe 嵌入 |
| `STAFFOS_PORTAL_BRIDGE` | `true` | 开启 `staffos-platform-portal-v1` 同源 Bridge（主题/路由/会话失效联动） |
| `ENTERPRISE_EMBEDDED_KEEP_NAV` | 留空（随 `STAFFOS_PORTAL_BRIDGE` 默认 `true`） | 保留 AgentStudio 左侧主导航，仅隐藏详情页底部重复账号入口 |
| `NGINX_REWRITE_STRIPPED_BASE_PATH` | `true` | 兼容 `platform-gateway` 对 `/apps/agentstudio/**` 执行 `StripPrefix=2` |

### 可选：Nacos 2.5 自动发现注册

若希望 `platform-iam` 每 10 秒自动发现并拉取 `/.well-known/staffos-manifest.yaml`，追加配置：

```env
STAFFOS_PLATFORM_NACOS_ENABLED=true
STAFFOS_PLATFORM_NACOS_SERVER_ADDR=nacos:8848
STAFFOS_PLATFORM_NACOS_USERNAME=nacos
STAFFOS_PLATFORM_NACOS_PASSWORD=<与 staffos-platform/deploy/.env 一致>
STAFFOS_PLATFORM_NACOS_SERVICE_NAME=agentstudio-api
```

---

## 4. 部署与接入步骤

### 4.1 网络隔离说明

AgentStudio 自身包含 `redis` 与 `db_postgres`，StaffOS 底座同样包含 `redis` 与 `postgres`。使用 `docker/docker-compose.staffos.yaml` 时，**仅 `nginx`（别名 `agentstudio-nginx`）与 `api`（别名 `agentstudio-api`）接入外部网络 `platform_net`**，避免容器名冲突。

### 4.2 启动 AgentStudio

```bash
cd docker
# 1. 基于 .env.staffos 配置 .env（填入上述 StaffOS 变量）
# 2. 从当前源码构建，并用同一版本的服务启动 Studio。
docker compose -f docker-compose.yaml -f docker-compose.staffos.yaml up --build -d
```

### 4.3 在 StaffOS 门户注册产品（二选一）

- **方式 A（推荐，Nacos 自动发现）**：开启 `STAFFOS_PLATFORM_NACOS_ENABLED=true`，等待约 10 秒，或在 StaffOS 门户「产品清单与集成中心」点击「立即扫描」。`platform-iam` 会自动拉取 `http://<api>:5001/.well-known/staffos-manifest.yaml`，完成三方合并并广播路由刷新。
- **方式 B（手动导入 Manifest）**：在 StaffOS 门户「产品清单与集成中心」手动导入 `docker/staffos-manifest.yaml`（可先 Dry-Run 预览，再正式同步）。

### 4.4 门户角色授权

在 StaffOS 门户「身份与权限中心 → 角色与授权」中，可直接使用自动生成的 3 个角色模板：
- `agentstudio:role:admin`（智能体平台管理员）
- `agentstudio:role:developer`（智能体开发者）
- `agentstudio:role:viewer`（智能体使用者）

将角色分配给对应用户/组织后，用户刷新门户顶部导航即可看到「智能体平台」入口。

---

## 5. 上线验收清单

1. **免密登录与首次进入无 401**：登录 StaffOS 门户后点击顶部「智能体平台」，服务端检测到尚无工作室访问/刷新凭证（`access_token` / `refresh_token` 及 `__Host-` 前缀变体）时会先跳转至登录页完成单点回调，单点完成前不提前请求 `/console/api/account/profile` 或 `/console/api/refresh-token`；iframe 自动完成单点登录进入工作台，无密码框闪现，左侧主导航正常显示。
2. **角色同步**：使用 StaffOS 超级管理员或持有 `agentstudio:workspace:admin` 的账号进入，具备工作空间管理权限；普通开发者以 `editor` 入组。
3. **资源授权**：管理员在「资源授权」页或资源卡片菜单中可加载 StaffOS 组织树与用户列表，并按人员/组织（含下级）授予可见/可编辑权限。
4. **登出与会话失效联动**：在 AgentStudio 内退出会同步失效 StaffOS BFF 会话；在门户退出或禁用账号后，最迟 60 秒内 AgentStudio 请求返回 401，并经 `staffos-platform-portal-v1` 的 `SESSION_EXPIRED` 消息通知门户跳转 `/auth/login`。
5. **应急入口**：本地管理员仍可通过 `/apps/agentstudio/signin?local=1` 使用邮箱密码排查问题。
6. **Manifest 端点**：在 `platform_net` 内 `curl -i http://agentstudio-api:5001/.well-known/staffos-manifest.yaml` 返回 HTTP 200、`application/yaml` 及 `X-Manifest-Sha256` 响应头。
