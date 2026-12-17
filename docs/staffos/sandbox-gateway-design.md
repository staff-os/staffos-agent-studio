# 独立沙箱容器：Sandbox Gateway 设计

> **状态：三期全部已实现**，代码在 [`staffos-sandbox-gateway/`](../../staffos-sandbox-gateway/)。
> 本文描述「每个 Agent Binding 一个独立沙箱容器」在本 fork 里怎么落地。契约部分全部实测自
> 上游源码，不是照着官方文档推断的；容器编排部分的做法取自
> `E:\staffosoffice\staffos-claw`（`services/backend/app/services/runtime/compute/docker_provider.py`），
> 那套代码已经在生产里跑过一轮，踩过的坑直接继承，不重新踩。
>
> 已对真实 Docker 跑通端到端（`staffos-sandbox-gateway/scripts/smoke.sh`）：真容器、
> 真命令、独立 PID 命名空间、空闲自动 pause、paused 后被请求唤醒、网关重启后重新认领、
> 孤儿报告不误报也不删除、销毁幂等且卷清干净；真抓一次 Home 快照（真 tar+zstd 流、真
> trailer 校验）并用它拉起一个新沙箱、验证文件还在；反向确认通道真删掉了 Dify 否认的容器、
> 没碰还活着的那个。裸 socket 与 docker-socket-proxy 两种形态都跑过；compose 配置本身
> 也起过一次，确认沙箱够不到 Docker API。另有一项可选检查（`SMOKE_PULL=1`）真的删掉镜像、
> 确认网关会把它拉回来——默认不开，因为这个 fork 面向离线部署，默认路径不该依赖 registry。

## 1. 要解决什么

当前部署里 Agent 的 shell 执行环境是**一个共享容器**（compose 里的 `local_sandbox`）：

| | 现在（`local` 后端） | 目标（`enterprise` 后端） |
|---|---|---|
| 容器 | 全部 Binding 共用一个 | 每 Binding 一个 |
| 文件隔离 | 目录分割 + Landlock 路径白名单 | 容器 rootfs + 独立 volume |
| PID 隔离 | **无**，`ps` 能看到别人的进程 | 有 |
| 网络隔离 | **无**，同容器内可互连本地端口 | 有 |
| 资源隔离 | **无**，一个 job 吃满 CPU 全员受影响 | cgroup 限额 |
| 爆炸半径 | 一次逃逸 = 全部租户的 Home 与 Workspace | 一次逃逸 = 一个 Binding |

对多租户部署来说，缺的不是功能而是边界：Landlock 管得住路径，管不住 `/proc`、管不住端口、
管不住 CPU。

## 2. 为什么这件事比看上去便宜

**Enterprise Gateway 的客户端代码在开源仓库里是完整的**，闭源的只有网关服务端。

- [`dify-agent/src/dify_agent/runtime_backend/enterprise.py`](../../dify-agent/src/dify_agent/runtime_backend/enterprise.py)
  —— 377 行，控制面调用、数据面代理、错误映射、失败清理全都在
- [`profile.py`](../../dify-agent/src/dify_agent/runtime_backend/profile.py) 第 31 行
  —— `Literal["local", "enterprise", "e2b"]`，`enterprise` 是合法取值，配置校验、装配、
  env 变量、官方文档、单测都齐
- [`docker-compose.yaml`](../../docker/docker-compose.yaml) 第 698 行
  —— `DIFY_AGENT_RUNTIME_BACKEND` 本来就是外部可配的

也就是说：把 `DIFY_AGENT_RUNTIME_BACKEND=enterprise` 一配，agent_backend 立刻按「每 Binding
一个沙箱」的模型工作，它只是会去请求一个我们目前没有的网关。**我们要写的只有那个网关。**

数据面协议（`/v1/jobs/*`、`/v1/snapshot/*`）同样是开源的，Go 实现见
[`dify-agent-runtime/internal/server/api.go`](../../dify-agent-runtime/internal/server/api.go)；
沙箱镜像 `dify-agent-local-sandbox` 本来就是我们自己构建的（已有 `-fix` 版本）。
网关只需要「管容器 + 转发」，不需要重写运行时。

## 3. 网关契约

全部反自 `enterprise.py`。认证头 `X-Inner-Api-Key`（token 为空时不发该头）。

### 3.1 控制面

| 方法 | 路径 | 请求 | 响应 | 出处 |
|---|---|---|---|---|
| POST | `/v1/sandboxes` | `{tenantId, homeSnapshotRef?}` | `{sandboxId}` | `create_binding` |
| DELETE | `/v1/sandboxes/{id}` | — | 任意 2xx；**404 视为已不存在** | `_delete_sandbox` |
| POST | `/v1/sandboxes/{id}/home-snapshots` | `{tenantId, agentId, homeSnapshotId}` | `{snapshotRef}` | `create_from_runtime` |
| DELETE | `/v1/home-snapshots/{ref}` | — | 任意 2xx | `HomeSnapshotBackend.delete` |

错误体统一 `{"reason": "...", "message": "..."}`，客户端 `_GatewayStatusError` 只读这两个字段，
其余一律当作 `response.text`。特殊状态码只有一个：**快照接口返回 413 会被映射成
`HomeSnapshotTooLargeError`**，其他 4xx/5xx 都退化成通用失败。

`DELETE /v1/home-snapshots/{ref}` 的 ref 走 `quote(ref, safe='/')` —— **斜杠不转义**，
所以 snapshotRef 可以是多段路径（如 `tenant-x/snap-1`），网关不要假设它是单段 ID。

### 3.2 数据面

```
{gateway}/proxy/<shellctl 原路径>
  headers: X-Sandbox-Id:    <sandboxId>
           X-Inner-Api-Key: <token>
           Authorization:   Bearer <同一个 token>
```

客户端把 `httpx.AsyncClient(base_url="{gateway}/proxy/")` 直接交给 `ShellctlClient`，后者按
`/v1/jobs/run` 这样的绝对路径发请求，httpx 合并后落到 `/proxy/v1/jobs/run`。网关剥掉 `/proxy`
前缀转发到 `http://<容器>:5004/` 即可。

客户端侧两个特性会影响网关行为：`follow_redirects=True`、
`transport=httpx.AsyncHTTPTransport(retries=3)`（**只重试连接建立失败，不重试 5xx**）。

### 3.3 三个容易写错的地方

**① 容器没起来时绝不能回 404。**

`acquire()` 的错误映射是这样的（`_is_missing_sandbox`）：

```python
exc.status_code == 404 or (exc.code or "").casefold() in {
    "not_found", "sandbox_expired", "sandbox_not_found"
}
```

命中即抛 `BindingLostError` —— 那是「**确认**资源已丢失」的语义，dify 侧据此判定这个 Binding
报废。所以网关在「容器存在但处于 paused / exited」时必须**阻塞等待它就绪**，就绪不了回 503
或 500，**不能回 404，也不能在 body 里写 `not_found`**。把「暂时没跑」误报成「已经没了」，
代价是用户的 Workspace 被当成垃圾回收。

**② 恢复要快。**

`acquire()` 拿到 lease 后立刻执行一条校验命令，`timeout=5.0`：

```sh
test -d /home/dify
test -d /workspace
```

这 5 秒里要装下：网关唤醒容器 + shellctl 起监听 + 跑完这条命令。`docker unpause` 是毫秒级，
`docker start` 到 shellctl 可用通常 1–3 秒，**没有余量**。选型结论：**空闲优先 pause 不 stop**
（见 §5.3）。

**③ 布局是写死的。**

`EnterpriseExecutionBindingBackend.layout` 的默认值是
`RuntimeLayout(home_dir="/home/dify", workspace_dir="/workspace")`，`profile.py` 装配时**不传**
这个参数，所以它不可配。沙箱镜像必须提供这两个目录；改路径只能改上游，那就要进注入点台账，
不值。

另外 `create_binding` 在网关返回 sandboxId 之后，会立刻通过 proxy 跑一段初始化脚本：

```sh
mkdir -p /home/dify
find /workspace -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
chmod 700 /home/dify /workspace
```

**它会清空 Workspace，但不动 Home。** 所以带 `homeSnapshotRef` 创建时，网关必须在**返回
sandboxId 之前**把快照恢复完 —— 恢复晚了不会被清掉（restore 写的是 `$HOME`），但客户端会在
Home 还没就绪时就开始用。

还有一条上游客户端已经替网关挡掉了：`existing_workspace_ref` 非空时直接抛
`SharedWorkspaceUnsupportedError`，请求根本不会发出来。网关不必实现 Workspace 共享。

## 4. 架构

```
                    ┌──────────────────────────────────────────┐
  agent_backend ───▶│  staffos-sandbox-gateway                 │
   (enterprise      │                                          │
    backend)        │  控制面  /v1/sandboxes  /v1/home-snapshots │
                    │  数据面  /proxy/*  ── 按 X-Sandbox-Id 路由 │
                    │  后台    空闲 pause / 孤儿巡检             │
                    └───────┬───────────────────┬──────────────┘
                            │ Docker Engine API │ HTTP :5004
                            │   (unix socket)   │
                    ┌───────▼───────┐   ┌───────▼────────┐
                    │ docker daemon │   │ sandbox-<id>   │ ← 每 Binding 一个
                    └───────────────┘   │  shellctl      │
                                        │  /home/dify    │ volume
                                        │  /workspace    │ volume
                                        └───────┬────────┘
                                                │ HTTP_PROXY
                                        ┌───────▼─────────┐
                                        │ agent_ssrf_proxy │
                                        └─────────────────┘
```

网关是**唯一**能碰 docker socket 的组件。agent_backend 不知道容器的存在，它只认 sandboxId。

### 语言选型：Go

不是偏好，有两条硬理由：

1. **HTTP Trailer。** 快照 `save` 把校验和放在 trailer 里（`X-Snapshot-Status` /
   `X-Snapshot-Sha256` / `X-Snapshot-Bytes`，见
   [`snapshot.go`](../../dify-agent-runtime/internal/server/snapshot.go)），流中途失败时服务端直接
   `panic(http.ErrAbortHandler)` —— **不读 trailer 就分不清「完整的快照」和「被截断的快照」**。
   Python 这边 httpx / aiohttp / urllib3 都没有暴露响应 trailer 的接口；Go 的
   `http.Response.Trailer` 是原生的。
2. **流式代理。** `/v1/jobs/{id}/wait` 是长轮询，`/log/tail` 是流式。`httputil.ReverseProxy`
   开箱即用，且默认转发 trailer。

附带好处：可以复用 `dify-agent-runtime` 的 go.mod、Makefile 与镜像构建链。

## 5. 容器编排

### 5.1 与 staffos-claw 的场景差异

claw 的 `DockerComputeProvider` 走的是「生成 compose 文件 + fork `docker compose up -d`」：

```python
compose = _build_compose_yaml(config)
with open(compose_path, "w") as f:
    yaml.dump(compose, f)
proc = await asyncio.create_subprocess_exec(
    "docker", "compose", "-f", compose_path, "up", "-d")
```

那套做法在 claw 的场景里是对的 —— **每个 AI 伙伴一个长命实例**，创建是低频操作，compose
文件留在磁盘上还方便人工排障。

我们的场景不同：**每个会话一个短命沙箱**，创建频率高一到两个数量级，且创建延迟直接计入用户
等待。fork 一次 `docker compose` 是几百毫秒到秒级，还要落盘一个 YAML。

**结论：网关直接调 Docker Engine API（unix socket），不 fork CLI。** 只用到 6 个调用：
`create` / `start` / `pause` / `unpause` / `inspect` / `remove`，外加 volume 的 `create` / `remove`。

代价要认：没有 compose 文件可看，人工排障得靠 label 和 `docker inspect`。所以 §5.4 的 label
约定是强制的，不是可选项。

### 5.2 沙箱容器规格

| 项 | 值 | 说明 |
|---|---|---|
| 名字 | `staffos-sandbox-<sandboxId>` | sandboxId 由网关生成（uuid4 hex） |
| 镜像 | `langgenius/dify-agent-local-sandbox:<tag>-fix` | 与 compose 里 `local_sandbox` 同一个 |
| volume | `evsbx-<id>-home` → `/home/dify`<br>`evsbx-<id>-work` → `/workspace` | named volume，见下 |
| 网络 | `staffos_sandbox_net`（连网关）<br>`local_sandbox_proxy_network`（连 squid） | 不映射任何宿主端口 |
| env | `SHELLCTL_AUTH_TOKEN=<每沙箱独立随机值>`<br>`HTTP_PROXY`/`HTTPS_PROXY=http://agent_ssrf_proxy:3128`<br>`NO_PROXY=localhost,127.0.0.1` | token 见 §7 |
| 资源 | `Memory` / `NanoCPUs` / `PidsLimit` | 默认 2 GiB / 1.0 CPU / 512 |
| 其他 | `RestartPolicy: none`、`AutoRemove: false` | 生命周期归网关，不归 docker |

**volume 而不是 bind mount。** 这一条是直接从 claw 那里学来的：`docker_constants.py` 里有一整个
`_mount_source_from_self()` 专门解决「后端自己在容器里，要给新容器写 bind source，而 compose
传进来的是相对路径」——

> 与其要求运维在 .env 里把同一个目录的绝对路径再写一遍（写错就是新建的智能体容器挂到空目录
> 上，且没有任何报错），不如直接问 docker：后端容器的 `/nodeskclaw-data` 挂的是宿主机哪儿。

named volume 从根上没有这个问题：路径由 daemon 自己解释，网关只给名字。**只有在需要把
Workspace 备份到 NFS 时才退回 bind**，那时必须把 claw 的反查逻辑一起搬过来（`docker inspect
$HOSTNAME` 读 `.Mounts` 反查宿主机路径），不要指望运维把绝对路径填对。

**seccomp。** claw 对需要 user namespace 的引擎放开了默认 seccomp：

```python
if rt_spec and rt_spec.needs_userns_sandbox:
    main_service["security_opt"] = ["seccomp=unconfined"]
```

我们**不需要**这条 —— shellctl 用的是 Landlock（LSM，不走 `clone(CLONE_NEWUSER)`），Docker 默认
seccomp profile 不拦它。保持默认 profile，别顺手抄这一行。但要记一条前提：**Landlock 需要宿主机
内核 ≥ 5.13**，低版本上 `SHELLCTL_ENABLE_PATH_ISOLATION` 会退化 —— 容器边界还在，容器内的路径
隔离没了。

### 5.3 生命周期

```
                  POST /v1/sandboxes
                         │
                         ▼
                    [creating] ──失败──▶ 清理 volume + 容器，回 5xx
                         │
                  (可选 restore 快照)
                         │
                         ▼
   ┌──── proxy 请求 ────▶ [running] ◀──── unpause ────┐
   │                        │                         │
   │                  空闲 5 min                  [paused]
   │                        └──── pause ──────────────┘
   │                                                  │
   │                                            空闲 30 min
   │                                                  ▼
   └──── proxy 请求 ──── start ────────────────── [stopped]
                                                      │
                     DELETE /v1/sandboxes/{id}        │
                         ▼                            │
                    [removing] ◀─────────────────────┘
                  容器 rm -f + volume rm
```

**为什么 pause 在前、stop 在后。** §3.3 ② 那 5 秒是硬约束：

- `pause` / `unpause` 是 cgroup freezer，毫秒级，**tmux 会话和运行中的 job 都活着**。
  代价是内存不释放。
- `stop` / `start` 释放内存，但会杀掉所有 tmux 会话 —— **运行中的 job 没了**。job 历史在
  volume 里的 SQLite 上，还在；正在跑的进程，没了。`acquire()` 只校验两个目录存在、不校验
  job，所以这在协议上合法，但对用户是「我那个跑了十分钟的脚本呢」。

所以：pause 是常态，stop 是内存压力下的兜底，两个阈值都要可配，且 **stop 阈值默认给得足够长
（30 min）**。

**触活点是 proxy 请求，不是控制面调用。** 每次 `/proxy/*` 打到某个 sandbox，就刷新它的
`lastSeen`。控制面只有创建和销毁，不代表用户在用。

**孤儿回收是未决问题，见 §11。**

### 5.4 从 claw 直接继承的六条

| # | 做法 | 出处 | 为什么 |
|---|---|---|---|
| 1 | `docker inspect` 用 `{{json .}}` 整体取回自己解析，不拼一串 `--format` 字段 | `docker_provider.py` `inspect_container()` | 「label 值和端口绑定里都可能有空格，按空格切分早晚会切错一次」。走 Engine API 时这条自动满足（本来就是 JSON） |
| 2 | **用 label 认领归属，销毁前必须确认** | 同上 / `BACKEND_COMPOSE_SERVICE` | claw 靠 `com.docker.compose.service` 分辨「这容器是不是我建的」。我们打 `staffos.sandbox=1` + `staffos.sandbox.id` + `staffos.sandbox.tenant-id`，**GC 只扫带 `staffos.sandbox=1` 的容器**。漏了这条，一次写错的清理会删掉同机上别人的容器 |
| 3 | 销毁走降级链，每步失败只 warning 不中断 | `destroy_instance()`：`compose down` → `docker rm -f` → `network rm` | `destroy_binding` 的契约要求「safe to retry」。我们的链是 `rm -f 容器` → `rm volume ×2`，任一步「已不存在」都算成功 |
| 4 | 拉镜像单独一步，不混在启动里 | `create_instance()` 的 `force_pull` 分支 | 「pull 失败要能给出自己的原因（registry 不通、tag 不存在、没有权限），混在 up 的输出里挑不出来」。网关只在启动时预拉一次，不在每次创建时拉 |
| 5 | 健康判定两层：容器状态 + HTTP 探针 | `health_check()` | 容器 `running` 不等于 shellctl 在听。创建后必须轮询 `GET /healthz` 直到 200 才返回 sandboxId |
| 6 | 并发配额显式计数 | `terminal/docker_exec.py` `_acquire_slot()` | 沙箱总数要有上限（`MAX_SANDBOXES`），到顶时创建请求回 429 并带明确 message，而不是让 docker 把宿主机吃穿 |

### 5.5 代码骨架

```go
// internal/sandbox/manager.go

type Manager struct {
    docker *client.Client
    cfg    Config
    mu     sync.RWMutex
    boxes  map[string]*Sandbox // sandboxId -> 运行时状态
}

type Sandbox struct {
    ID          string
    ContainerID string
    TenantID    string
    Token       string // 该沙箱私有的 SHELLCTL_AUTH_TOKEN
    Addr        string // 容器在 sandbox_net 上的 IP:5004
    LastSeen    atomic.Int64
}

func (m *Manager) Create(ctx context.Context, tenantID, snapshotRef string) (_ *Sandbox, err error) {
    if m.count() >= m.cfg.MaxSandboxes {
        return nil, ErrCapacity // → 429（claw 经验 6）
    }
    id := newID()
    // 失败即回滚：容器与 volume 都可能只建了一半。enterprise.py 的
    // _delete_sandbox_best_effort 说明客户端也会补一刀，但不能指望它。
    defer func() {
        if err != nil {
            m.destroyBestEffort(context.WithoutCancel(ctx), id)
        }
    }()

    if err = m.createVolumes(ctx, id); err != nil {
        return nil, err
    }

    token := randomToken()
    cc := &container.Config{
        Image: m.cfg.SandboxImage,
        Labels: map[string]string{ // claw 经验 2：归属标记
            "staffos.sandbox":           "1",
            "staffos.sandbox.id":        id,
            "staffos.sandbox.tenant-id": tenantID,
        },
        Env: []string{
            "SHELLCTL_AUTH_TOKEN=" + token,
            "HTTP_PROXY=" + m.cfg.EgressProxy,
            "HTTPS_PROXY=" + m.cfg.EgressProxy,
            "NO_PROXY=localhost,127.0.0.1",
        },
    }
    hc := &container.HostConfig{
        Mounts:        volumeMounts(id),
        RestartPolicy: container.RestartPolicy{Name: "no"},
        Resources: container.Resources{
            Memory:    m.cfg.MemBytes,
            NanoCPUs:  m.cfg.NanoCPUs,
            PidsLimit: &m.cfg.PidsLimit,
        },
        // 注意：不设 SecurityOpt。shellctl 走 Landlock，不需要放开 seccomp
        // （claw 那条 seccomp=unconfined 是给 bubblewrap 的，别抄）
    }
    // ... create / connect networks / start

    if err = m.waitHealthy(ctx, sb); err != nil { // claw 经验 5
        return nil, err
    }
    if snapshotRef != "" {
        // 必须在返回 sandboxId 之前完成：客户端拿到 id 就会开始用 Home
        if err = m.restoreHome(ctx, sb, snapshotRef); err != nil {
            return nil, err
        }
    }
    return sb, nil
}
```

代理这一侧，关键是**等待而不是 404**（§3.3 ①）：

```go
// internal/gateway/proxy.go

func (g *Gateway) handleProxy(w http.ResponseWriter, r *http.Request) {
    id := r.Header.Get("X-Sandbox-Id")
    sb, err := g.mgr.Ensure(r.Context(), id) // paused→unpause, stopped→start, 阻塞至就绪
    switch {
    case errors.Is(err, sandbox.ErrNotFound):
        // 真的不存在（容器与 volume 都没了）才给 404 —— 这会让 dify 侧
        // 把 Binding 判为 BindingLost 并回收 Workspace
        writeErr(w, 404, "sandbox_not_found", "sandbox does not exist")
        return
    case err != nil:
        // 只是没唤醒起来：503，绝不能带 not_found 字样
        writeErr(w, 503, "sandbox_unavailable", err.Error())
        return
    }
    sb.LastSeen.Store(time.Now().Unix())

    r.URL.Path = strings.TrimPrefix(r.URL.Path, "/proxy")
    // 关键：把网关的全局 token 换成该沙箱的私有 token（见 §7）
    r.Header.Set("Authorization", "Bearer "+sb.Token)
    r.Header.Del("X-Inner-Api-Key")
    g.reverseProxyTo(sb.Addr).ServeHTTP(w, r)
}
```

## 6. Home 快照

上游官方文档对企业网关的说明是 `immutable Home Snapshot operations remain unsupported`
（[`dify-agent/docs/dify-agent/guide/index.md`](../../dify-agent/docs/dify-agent/guide/index.md)
第 55 行）—— **Dify 自己的网关现阶段也没做快照。** 所以一、二期直接对两个快照端点回 501，
功能上不落后于官方企业版；三期把它做了，实现在
[`internal/sandbox/snapshot.go`](../../staffos-sandbox-gateway/internal/sandbox/snapshot.go)
与 [`internal/snapstore/`](../../staffos-sandbox-gateway/internal/snapstore/)。

**默认是开着的**（`STAFFOS_SANDBOX_SNAPSHOT_ENABLED=true`）。一开始按「和官方企业网关对齐」
默认关掉，那是错的：上游的 Agent Build Apply——编排界面上的「保存草稿」——每次都要抓一次
Home 快照（`services/agent/composer_service.py` 的 `_apply_agent_app_build_draft_in_transaction`
无条件调 `AgentHomeSnapshotService.create_for_build_apply`），关着时前端拿到
`agent_home_snapshot_create_failed` / 502，这台部署上的智能体一个都改不了。显式关掉时两个端点
仍回 501 —— 那是「这个部署不做快照」的意思，和「这一次抓取失败了」不是一回事，上游也是这么读的。

材料是现成的，shellctl 两个端点都已开源：

- `POST /v1/snapshot/save`，body `{"excludes": [...]}`，返回 `application/octet-stream`
  （Home 的 tar+zstd 流）+ trailer `X-Snapshot-Status: ok` / `X-Snapshot-Sha256` / `X-Snapshot-Bytes`
- `POST /v1/snapshot/restore`，body 是同样的流，返回 `{entries, bytesWritten}`

网关侧有五点，前四点是当初预判的，第五点是做的时候撞出来的：

1. **必须读 trailer。** `X-Snapshot-Status != "ok"` 的流是残缺的，落盘了就是一个永远恢复不出来
   的快照。流中途失败时服务端 `panic(http.ErrAbortHandler)`，HTTP 层看到的只是连接断开，
   **状态码依然是 200**。这条是整个快照客户端不用反向代理、手写一遍的唯一理由
   （`verifyTrailers`），也是 Go 而非 Python 的理由之一（§4）。
2. **单并发。** 服务端用 `gate sync.Mutex` + `TryLock`，冲突回 **409 `snapshot_busy`**。
   实现选择是**原样往上抛**：`create_from_runtime` 的 `snapshot_timeout` 只有 35 秒，
   拿它去重试，只会把一个清楚的冲突变成一个没有信息的超时。
3. **413 是唯一被特殊对待的状态码。** 超过配额时必须回 413，客户端才会给出
   `HomeSnapshotTooLargeError`；回 400 或 500 只会得到一句通用失败。所以上限由网关自己卡
   （`STAFFOS_SANDBOX_SNAPSHOT_MAX_BYTES`，边收边计数，超了立刻中止），不是等磁盘写满。
4. **快照的是 `$HOME`**，由容器的 HOME 环境变量决定（`resolveHome()` 拿不到就 500）。镜像里
   HOME 必须等于 `/home/dify`，和 §3.3 ③ 的 layout 对齐。
5. **恢复必须发生在 `create_binding` 返回 sandboxId 之前。** 客户端拿到 id 就立刻跑初始化脚本
   （清空 Workspace、chmod 两个目录）并开始用 Home，晚到的恢复会盖在活数据上。所以
   `Create()` 里恢复排在 `waitReady` 之后、状态置 running 之前，恢复失败则整个创建失败并回滚
   ——上游把「返回了 id」当作「Home 可用」，没有中间态。

**存储与 ref。** archive 落在网关本机目录（`STAFFOS_SANDBOX_SNAPSHOT_DIR`，compose 里是独立卷
`staffos_sandbox_snapshots`），布局 `{root}/{tenantId}/{homeSnapshotId}.tar.zst` 加一个同名
`.json` 记 sha256、字节数、创建时间。snapshotRef 就是 `{tenantId}/{homeSnapshotId}`，带斜杠是
允许的（§3.1）。

ref 直接来自 URL，所以 `CleanRef` 是**拒绝**不合法的 ref 而不是规整它。`path.Clean` 会把
`../escape` 洗成 `escape` —— 写入确实还在根目录里，但两个不同的 ref 就映射到了同一个归档，
一个 Binding 可以通过点的个数去覆盖另一个 Binding 的 Home。同理 `tenant//snap`、`./tenant/snap`
这些也一律拒绝：一个需要被清洗的 ref，不是这套系统产生的。

落盘是「先写元数据、再 rename archive」的两步，中途崩溃留下的是「有元数据没归档」（`Open`
报缺归档），而不是「有归档但无法校验」。抓取失败时 `Abort()` 删临时文件，**ref 下什么都不会出现**
——半截归档和完整归档长得一模一样，这是唯一能保证它不会被后来的恢复捡走的做法。

## 7. 网络与安全边界

**每沙箱一个独立 token。** 这条不是锦上添花：`enterprise.py` 把**同一个** `auth_token` 既当网关的
`X-Inner-Api-Key`、又当 shellctl 的 `Bearer`。如果网关原样转发，那么所有沙箱共享同一个 shellctl
token —— 只要沙箱之间网络可达，A 就能拿这个 token 直接驱动 B 的 shellctl 执行命令。

做法：网关给每个容器注入随机 `SHELLCTL_AUTH_TOKEN`，转发时**重写** Authorization 头（见 §5.5
骨架）。这样即便网络上可达也用不了。

**为什么不给每个沙箱单独建一张 docker network。** 那是更彻底的隔离（claw 就是每实例一张
`{slug}-net`），但 docker 默认地址池只有 `172.17.0.0/16` 那一段可切，几百张网络会把地址池耗尽
—— 需要改 daemon 的 `default-address-pools`，这是一项宿主机级配置，不该由一个应用的部署去要
求。独立 token + 共享网络覆盖同样的威胁，且没有这个上限。真需要网络级隔离时（同机跨租户强
合规），再上独立 network 并同步调整地址池。

**出网。** 沙箱不接 `default` 网络，只接 `staffos_sandbox_net`（够到网关）和
`local_sandbox_proxy_network`（够到 squid），`HTTP_PROXY` 指向 `agent_ssrf_proxy:3128`。这与现在
`local_sandbox` 的隔离形态一致，白名单沿用 `squid-agent.conf.template`。

**docker socket 是本方案最大的新增攻击面。** 能创建容器 ≈ 能提权到宿主 root。三档，按部署环境选：

| 档 | 做法 | 适用 |
|---|---|---|
| 低 | 直接挂宿主 `/var/run/docker.sock` 给网关 | 单机 PoC / 内部演示 |
| 中 | 走 socket 代理（如 `docker-socket-proxy`）只放行 containers / volumes / networks 相关 API | 单机生产 |
| 高 | 网关跑在独立的 docker host（远程 `DOCKER_HOST` over mTLS）或换 K8s provider | 多租户生产 |

**默认给中档**，低档只在 `.env` 里显式开。二期已把中档接进 compose 并实测：
`tecnativa/docker-socket-proxy` 配 `CONTAINERS/VOLUMES/NETWORKS/POST=1` 时，网关用到的
八个调用（含启动时的 `GET /_ping`）全部放行，而 `GET /images/json` 与 `GET /info` 返回 403。
socket proxy 单独占一张网（`staffos_docker_api_net`），**沙箱不在这张网上** —— 实测沙箱
里既解析不到它的主机名也连不上它的端口。这条边界是硬的：沙箱一旦够到 Docker API，
就能自己建容器，本设计画的所有边界随之失效。

## 8. 配置项

网关自己（`staffos-sandbox-gateway` 服务）：

```bash
STAFFOS_SANDBOX_GATEWAY_LISTEN=:5010
STAFFOS_SANDBOX_GATEWAY_TOKEN=<与 agent_backend 共享，等于 X-Inner-Api-Key>
STAFFOS_SANDBOX_IMAGE=langgenius/dify-agent-local-sandbox:1.17.1-fix
STAFFOS_SANDBOX_NETWORK=staffos_sandbox_net
STAFFOS_SANDBOX_EGRESS_PROXY=http://agent_ssrf_proxy:3128
STAFFOS_SANDBOX_MAX=200              # 总数上限，到顶回 429
STAFFOS_SANDBOX_MEM=2g
STAFFOS_SANDBOX_CPUS=1.0
STAFFOS_SANDBOX_PIDS=512
STAFFOS_SANDBOX_IDLE_PAUSE=5m        # 空闲多久 pause
STAFFOS_SANDBOX_IDLE_STOP=30m        # 空闲多久 stop（会杀掉运行中的 job）
STAFFOS_SANDBOX_SNAPSHOT_ENABLED=true # 关掉等于关掉保存草稿，见 §6
DOCKER_HOST=unix:///var/run/docker.sock
```

agent_backend 侧（全部是上游已有的变量，只是改值）：

```bash
DIFY_AGENT_RUNTIME_BACKEND=enterprise
DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_ENDPOINT=http://staffos_sandbox_gateway:5010
DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_AUTH_TOKEN=<同上 TOKEN>
DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_TIMEOUT=30
DIFY_AGENT_ENTERPRISE_SANDBOX_PROXY_TIMEOUT=60
DIFY_AGENT_ENTERPRISE_SANDBOX_SNAPSHOT_TIMEOUT=35
```

**这一项不挂 `ENTERPRISE_MODE` 总开关。** 和 [data-scoping.md](data-scoping.md) 里
`STAFFOS_DATA_SCOPING_ENABLED` 同理，但理由更硬：它需要一项额外的基础设施（网关容器 +
docker socket 访问权）。总开关一开就切过去，会让没部署网关的环境里所有 Agent 直接不可用，
而且报错在 agent_backend 启动时才出现（`enterprise_sandbox_gateway_endpoint is required`）。
必须显式配 `DIFY_AGENT_RUNTIME_BACKEND=enterprise`。

## 9. 部署接线

`docker/docker-compose.yaml` 需要的改动：

1. 新增 `staffos_sandbox_gateway` 服务：挂 docker socket（或指向 socket proxy），接
   `agent_sandbox_network`（让 agent_backend 够到）与 `staffos_sandbox_net`（让它够到沙箱）
2. 新增 `staffos_sandbox_net` 网络
3. `agent_backend` 的 environment 增加 `DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_*` 三行透传
4. `local_sandbox` 服务**保留不动** —— `DIFY_AGENT_RUNTIME_BACKEND` 不切到 `enterprise` 时它仍是
   默认路径，也是出问题时的回退目标

`docker/envs/staffos.env.example` 增加一节，注明「这一项不随 ENTERPRISE_MODE 打开」；
`docker/.env.staffos`（真正拷成 `.env` 的那份部署模板）把全部开关按默认值列出来
（快照默认开，回收默认关）—— compose 插值只读 `.env` 一个文件，写在 `envs/*.env` 里的值
到不了插值这一步。

## 10. 对上游文件的改动面：零

按 [README.md](README.md) 的定制约束核对：

| 位置 | 性质 | 是否进注入点台账 |
|---|---|---|
| `staffos-sandbox-gateway/`（新目录） | 全新旁路服务 | 否（不是上游文件） |
| `docker/docker-compose.yaml` | 追加 service + network + 3 行 env | **是**，需登记 |
| `docker/envs/staffos.env.example` | 企业自有文件 | 否 |
| `docker/.env.staffos` | 企业自有文件（部署模板） | 否 |
| `api/controllers/staffos/sandbox_bindings.py`（新文件） | 反向确认通道，挂在已有的 staffos 蓝图上 | 否（企业自有目录） |
| `docs/staffos/sandbox-gateway-design.md` | 本文件 | 否 |

`dify-agent/`、`dify-agent-runtime/`、`web/` **一行都不动**。`api/` 只多一个企业自有目录下的
新文件（三期的反向确认通道），沿用 `controllers/staffos/` 这个已有蓝图和 `inner_api_only`
这个已有装饰器，上游文件仍然一行不改；它引用的上游符号登记在 `scripts/staffos_verify.py`
的 `DEPENDENCIES` 里，上游改名会在合并时报出来，而不是等到运行期。`enterprise.py` 是上游代码，
将来上游改了契约我们跟着改网关就行 —— 那是我们自己文件里的改动，不产生合并冲突。这是本方案
相对「在 `profile.py` 里加一个 `docker` 后端」的主要优势：后者要改上游的 Literal、校验分支和装配
分支，三处，且每次合并上游都要对一遍。

## 11. 风险与未决

| # | 问题 | 现状 |
|---|---|---|
| 1 | ~~孤儿容器仍需人工清理~~ | **已完成。** 二期把 `lastSeen` 持久化并做了巡检，但只报告不删——「很久没人碰」区分不了「Dify 删了 Binding」和「用户休假两周」，那个答案只有 Dify 知道。三期补上了去问的渠道：网关把候选 id POST 给 `/staffos/api/sandbox-bindings/resolve`，Dify 查 `agent_workspace_bindings` 与 `agent_workspaces` 两张表逐个回 active / retired / unknown，网关只删它明确不认的。三道闸门必须同时成立（已在孤儿报告里 + Dify 答了这个 id + 答案是 retired/unknown），任何一步失败都保留。默认仍不删（`STAFFOS_SANDBOX_RECLAIM=false`）：先用 `POST /v1/orphans/reclaim` 空跑看几轮，再打开 |
| 2 | ~~网关重启后的状态恢复~~ | **已完成。** 一期做认领（id 从 label、token 从容器 env），二期补上 `lastSeen` / `firstSeen` 的持久化（`STAFFOS_SANDBOX_STATE_FILE`，原子写，读不出来时降级为「从现在开始计时」而不是拒绝启动） |
| 3 | 容量与调度 | 单机 `MAX_SANDBOXES` 到顶就 429，agent_backend 那边表现为创建 Binding 失败。多机需要一层调度，本设计不覆盖 |
| 4 | `stop` 杀掉运行中的 job | §5.3 已说明。协议上合法，体验上是「我的长任务没了」。默认阈值给到 30 分钟，但**没有机制把这件事告诉用户** |
| 5 | ~~镜像拉取延迟~~ | **已完成。** 实现时发现这条比「延迟」严重：Engine API 的 `/containers/create` **不会隐式拉镜像**，缺镜像时直接 404，所以没有预拉的话，全新宿主机上每一次创建都失败，且报错看着像网关坏了而不是像镜像不在。现在启动时 `EnsureImage`：已存在就跳过（离线机器 `docker load` 后没有 registry 可连），不存在才拉，拉不动就拒绝启动。socket 代理需要放行 `IMAGES`（compose 里默认已放行）；关着也支持——网关会明说「没被允许查看」然后继续，而不是假装查过了 |
| 6 | 上游契约漂移 | `enterprise.py` 随上游演进。合并上游后要重跑网关的契约测试 —— 建议照着 `enterprise.py` 写一组针对网关的黑盒测试，跟 `scripts/staffos_verify.py` 一起跑 |
| 8 | 网关依赖一张自己不接入的网络 | 沙箱的出网网络（`staffos_sandbox_egress_net`）是由 Squid 那个服务声明才被 compose 创建的，网关自己不接它。二期实测到的失败形态很难查：**网关健康、healthcheck 绿、每一次建沙箱都失败**，原因只在网关日志里。现在启动时会校验每张配置的网络存在（`VerifyNetworks`），缺了就拒绝启动；compose 那边也加了 `depends_on: agent_ssrf_proxy` |
| 9 | 快照存量无人回收 | 快照的生命周期归 Dify：它建、它删（`HomeSnapshotBackend.delete`）。网关这边没有过期策略，也**不应该有**——理由和孤儿容器一模一样，网关分不清「没人再引用」和「引用的人还没回来」。区别在于快照的 ref 存在 Dify 的表里，所以真要做，走的是同一条反向确认通道，不是一个新机制。现阶段：盯住 `staffos_sandbox_snapshots` 卷的用量 |
| 7 | Landlock 与内核版本 | 宿主内核 < 5.13 时容器内路径隔离退化，只剩容器边界。ARM 离线部署那批机器要单独确认（见 [arm-offline-deployment-guide.md](arm-offline-deployment-guide.md)） |

## 12. 分期

| 期 | 范围 | 产出 |
|---|---|---|
| 一 | 控制面 4 个端点（快照回 501）+ `/proxy` + pause/stop/唤醒 + label 认领 + 容量上限 + 重启后按 label 重新认领 | **已完成**：单机可用，Go 测试 + 真机冒烟均通过 |
| 二 | 元数据持久化（`lastSeen` 跨重启）+ 孤儿巡检（只报告）+ socket proxy 接线 | **已完成**：Go 测试 + 两种 socket 形态的真机冒烟 + compose 实起 |
| 三 | 快照（含 trailer 校验、413、409）+ 孤儿自动回收所需的反向确认通道 | **已完成**：Go 测试 + Python 单测（真 schema）+ 两种 socket 形态的真机冒烟，冒烟里真抓真恢复真回收 |

实际落地：网关本体 3540 行 Go（零外部依赖，只用标准库），测试与测试替身 3733 行，
外加 compose 接线、`docker/envs/staffos.env.example` 两节、Dify 侧一个新控制器加 10 条
针对真 schema 的查询测试，以及注入点台账条目 127 与 6 个新登记的上游符号依赖。

实现与设计的三处出入，都记在这里：

1. **重启认领提前到了一期。** 原计划放二期，但不做的话网关一重启，所有在跑的沙箱就再也
   路由不到了——一期根本没法演示。id 在 label 上、token 在容器 env 里，认领是一次 list
   加若干次 inspect，几乎是白送的；真正需要持久化的只有 `lastSeen`，那个仍在二期。
2. **网关容器不发布端口。** compose 里它只挂在两张 internal 网络上，agent_backend 通过
   内部网络访问。冒烟脚本要从宿主 curl，所以那里额外接了一张普通网桥——`--internal`
   网络不路由发布端口，这一点在脚本注释里写着，别照抄到部署里。
3. **shellctl 端口做成了可配置**（`STAFFOS_SANDBOX_SHELLCTL_PORT`，默认 5004）。纯粹是为了
   让 HTTP 层的测试能指向一个 stub；部署时不要改它。

二期又多出两处，都是实测逼出来的：

4. **多了一次启动时的网络校验**（§11 第 8 条）。原计划里没有这一步——是 compose 实起时
   撞上的：网关健康、healthcheck 绿、每次建沙箱都失败，而失败原因只在它自己的日志里。
   现在缺网络就拒绝启动。
5. **状态文件「留空 = 关闭」得单独实现**。配置里其余项都用 `env(key, default)`，它把
   空值当成未设置；而持久化需要区分「没配 = 用默认路径」和「显式设空 = 不落盘」，
   所以这一项走 `os.LookupEnv`。这条和企业 env 里「不写 ≠ 写 false」是同一个道理。

三期又多出三处：

6. **`api/` 破了「一行都不动」，但破的方式是加文件不是改文件。** 反向确认通道必须由 Dify
   回答——只有它有 Binding 表。落点选在已有的 `controllers/staffos/` 蓝图
   （`/staffos/api`，`app_factory._LICENSE_GATED_SURFACES` 不门控它，这是对的：垃圾回收
   不该因为 license 过期而停摆），鉴权直接复用上游的 `inner_api_only`。上游文件仍然零改动。
7. **要查两张表，不是一张。** 企业后端把 Binding 和它的 Workspace 当作同一个物理沙箱分配
   （`ExecutionBindingAllocation(binding_ref=sandbox_id, workspace_ref=sandbox_id)`），
   同一个 id 会同时出现在 `agent_workspace_bindings.backend_binding_ref` 和
   `agent_workspaces.backend_workspace_ref`。只读前者，会把一个还活着的 Workspace 报成
   孤儿然后删掉。任一张表里是 ACTIVE 就算活着。
8. **`POST /images/create` 是「先回 200，再在流里报错」。** 和快照 trailer 完全同一类陷阱：
   只看状态码，一次失败的拉取会被当成成功，真相要等到之后每一次 `create` 都报
   `no such image` 才浮出来。所以 `scanPullStream` 逐行扫 `error` / `errorDetail`，
   流提前断掉也算失败。
9. **快照抓取会刷新 `lastSeen`，尽管它是控制面调用。** §5.3 说触活点只是 proxy 请求，
   这里是有意的例外：抓取过程中沙箱必须保持运行，而如果它已经空闲超过 `IDLE_PAUSE`，
   不触活就会被巡检在抓到一半时 pause 掉，快照流随即挂住直到超时。代价是抓一次快照会把
   孤儿判定推后一个 `ORPHAN_AFTER` —— 可以接受，因为回收本来就还要过 Dify 那一关。
10. **答案有缺口就整份作废。** Dify 没提到的 ref 是「没回答」，不是「不存在」。把缺口当
   unknown 处理，正是会删掉活数据的那个方向，所以客户端直接拒收整份响应、这一轮什么都不删
   （`resolveBatch` 里逐个核对请求过的 ref）。同理，`STAFFOS_SANDBOX_RECONCILE_TOKEN`
   **没有**从 `INNER_API_KEY` 取默认值：那个值写在 `envs/staffos.env` 里，env_file 不参与
   compose 插值，写个默认值只会静默读成空串。
