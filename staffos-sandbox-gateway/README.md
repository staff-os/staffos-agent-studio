# staffos-sandbox-gateway

给 dify-agent 的 **Enterprise Gateway 实现**：每个 Agent Binding 一个独立的沙箱容器，
拿到 PID、文件系统、网络与资源四重隔离。

配上这个网关，`DIFY_AGENT_RUNTIME_BACKEND=enterprise` 就能用了 —— 上游那条代码路径
（`dify-agent/src/dify_agent/runtime_backend/enterprise.py`）本来就是完整的，缺的只是
一个网关服务端。

设计与取舍见 [docs/staffos/sandbox-gateway-design.md](../docs/staffos/sandbox-gateway-design.md)，
**改这个服务之前先读它**，尤其是 §3.3 那三条容易写错的地方。

> **三期全部已实现。** Home 快照**默认开着**——上游每保存一次 Agent 草稿（Build Apply）
> 都要抓一次快照，关掉（`STAFFOS_SANDBOX_SNAPSHOT_ENABLED=false`）等于让这台部署上的
> 智能体一个都改不了。孤儿自动回收仍默认关闭，要配上通往 Dify 的反向确认通道并显式
> `STAFFOS_SANDBOX_RECLAIM=true`。

## 它做什么

|        |                                                                                                 |
| ------ | ----------------------------------------------------------------------------------------------- |
| 控制面 | `POST /v1/sandboxes` 建沙箱（可带 `spec` 覆盖镜像与配额）、`DELETE /v1/sandboxes/{id}` 拆沙箱   |
| 快照   | `POST /v1/sandboxes/{id}/home-snapshots` 抓 Home、`DELETE /v1/home-snapshots/{ref}` 删档        |
| 数据面 | `/proxy/*` 按 `X-Sandbox-Id` 反代到对应容器的 shellctl（5004）                                  |
| 运维   | `GET /v1/orphans` 看疑似废弃的沙箱、`POST /v1/orphans/reclaim` 跑一次回收（默认空跑）           |
| 后台   | 空闲 pause / 再空闲 stop；启动时按 label 认领已有容器；定期巡检（配了通道才回收）；按需补预热池 |
| 启动时 | 校验每张配置的网络存在、确认沙箱镜像在（不在就拉一次），缺了就拒绝启动                          |

沙箱容器用的就是 compose 里 `local_sandbox` 那个镜像
（`langgenius/dify-agent-local-sandbox`），不需要另做镜像。

### 建沙箱时的可选 `spec`

```json
{
  "tenantId": "...",
  "homeSnapshotRef": "...",
  "spec": {
    "image": "staffos/sandbox:1.0",
    "memoryMb": 4096,
    "cpus": 2.5,
    "pidsLimit": 1024
  }
}
```

这是对既有契约的**扩展**：上游调用方只发 `{tenantId, homeSnapshotRef?}`，不知道有这个
字段，所以不带它必须和以前完全一样。因此每个字段都是可选的，而且**零值＝部署默认值而不是
「不限制」**——Docker 把 0 读成无限制，放行零值会让一个只想换镜像的 Environment 变成一个
没有内存上限的容器。

`image` 必须在 `STAFFOS_SANDBOX_IMAGE_ALLOWLIST` 里，否则 400 `sandbox_spec_rejected`：
能指定任意 image ref 就等于能在宿主的 Docker daemon 上跑任意容器。控制面那边
（Managed Agents 的 Environment）在写入时已经拦过一道，这里是第二道——两道都要有，
因为网关不假设调用方是谁。

## 跑起来

```bash
make build && make test

STAFFOS_SANDBOX_GATEWAY_TOKEN=$(openssl rand -hex 32) \
STAFFOS_SANDBOX_IMAGE=langgenius/dify-agent-local-sandbox:1.17.1-fix \
STAFFOS_SANDBOX_NETWORK=staffos_sandbox_net \
  ./bin/staffos-sandbox-gateway
```

打镜像：`make image`（内网用 `make image-cn`，走 goproxy.cn 与阿里云 apk 源）。

## 验证

`make test` 用假 daemon + stub shellctl 覆盖生命周期与 HTTP 契约，不需要 docker。

`make smoke` 是另一半：对**真实 docker 与真实沙箱镜像**跑一遍端到端 —— 建容器、
通过 proxy 执行命令、确认独立 PID 命名空间、等空闲 pause、再用一次请求把它唤醒、
重启网关确认它重新认领、孤儿报告既不误报也不删东西、确认未知沙箱才 404、
销毁两次并检查卷清干净；再抓一次真的 Home 快照（真 tar+zstd 流、真 trailer 校验）、
用它拉起新沙箱并验证文件还在、确认未知 ref 是 404 而不是一个空 Home、删两次快照；
最后种一个带我们 label 的野容器，确认空跑只报告、`?apply=true` 才删、且活着的沙箱没被碰。
需要 docker，以及本地有沙箱镜像。

`SMOKE_PULL=1 make smoke` 额外验证启动时的预拉：删掉一个小镜像，确认网关会把它拉回来。
默认不开——这个 fork 面向离线部署，默认路径不该依赖 registry。

回收那几步要有个东西扮演 Dify —— `scripts/reconcile-stub/` 就是干这个的（一个只会说
「retired」的最小 HTTP 服务）。它不是网关的一部分，只在冒烟镜像里一起打包。

`SMOKE_SOCKET_PROXY=1 make smoke` 跑同一套，但让网关走 `docker-socket-proxy`
而不是裸 socket —— 也就是生产该用的形态。两种都应该通过。

冒烟脚本里网关是**以容器方式**跑的 —— 生产就是这么部署的，也是 Docker Desktop 上
唯一能拿到 docker socket 的方式。脚本额外给它接了一张普通网桥只是为了从宿主 curl：
`--internal` 网络不路由发布端口，**部署时不要照抄这一条**。

## 配置

| 变量                                   | 默认                                             | 说明                                                                                          |
| -------------------------------------- | ------------------------------------------------ | --------------------------------------------------------------------------------------------- |
| `STAFFOS_SANDBOX_GATEWAY_TOKEN`        | —                                                | **必填**，与 agent_backend 的 `DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_AUTH_TOKEN` 相同         |
| `STAFFOS_SANDBOX_GATEWAY_LISTEN`       | `:5010`                                          | 监听地址                                                                                      |
| `DOCKER_HOST`                          | `unix:///var/run/docker.sock`                    | 也支持 `tcp://`；**不支持 TLS**，远程 daemon 请走 socket proxy                                |
| `STAFFOS_SANDBOX_IMAGE`                | `langgenius/dify-agent-local-sandbox:1.17.1-fix` | 沙箱镜像                                                                                      |
| `STAFFOS_SANDBOX_IMAGE_ALLOWLIST`      | 空                                               | 建沙箱时 `spec.image` 可以指定哪些镜像，逗号分隔；**空 = 只给上面那个默认镜像**，指定即回 400 |
| `STAFFOS_SANDBOX_NETWORK`              | `staffos_sandbox_net`                            | 沙箱与网关之间的网络                                                                          |
| `STAFFOS_SANDBOX_EXTRA_NETWORK`        | 空                                               | 第二张网，通常是通往 squid 的 `local_sandbox_proxy_network`                                   |
| `STAFFOS_SANDBOX_EGRESS_PROXY`         | 空                                               | 注入沙箱的 `HTTP_PROXY` / `HTTPS_PROXY`                                                       |
| `STAFFOS_SANDBOX_MAX`                  | `200`                                            | 本机沙箱总数上限，到顶回 429                                                                  |
| `STAFFOS_SANDBOX_POOL_SIZE`            | `0`                                              | 预热池大小；`0` 关闭。池成员是**真容器占真内存**，且计入 MAX，所以必须小于 MAX                |
| `STAFFOS_SANDBOX_MEM`                  | `2g`                                             | 单沙箱内存上限                                                                                |
| `STAFFOS_SANDBOX_CPUS`                 | `1.0`                                            | 单沙箱 CPU 上限                                                                               |
| `STAFFOS_SANDBOX_PIDS`                 | `512`                                            | 单沙箱进程数上限                                                                              |
| `STAFFOS_SANDBOX_IDLE_PAUSE`           | `5m`                                             | 空闲多久 pause                                                                                |
| `STAFFOS_SANDBOX_IDLE_STOP`            | `30m`                                            | 空闲多久 stop —— **会杀掉运行中的 job**                                                       |
| `STAFFOS_SANDBOX_SWEEP_INTERVAL`       | `30s`                                            | 空闲扫描间隔                                                                                  |
| `STAFFOS_SANDBOX_READY_TIMEOUT`        | `60s`                                            | 等待沙箱就绪的上限                                                                            |
| `STAFFOS_SANDBOX_STOP_TIMEOUT`         | `10s`                                            | 停容器时给的宽限                                                                              |
| `STAFFOS_SANDBOX_SHELLCTL_PORT`        | `5004`                                           | 沙箱内 shellctl 端口，一般不用改                                                              |
| `STAFFOS_SANDBOX_STATE_FILE`           | `/var/lib/staffos-sandbox-gateway/state.json`    | 活跃时间落盘；**显式设空串**才是关闭，不写是用默认路径                                        |
| `STAFFOS_SANDBOX_ORPHAN_AFTER`         | `168h`                                           | 闲置多久算疑似废弃；`0` 关掉这一半巡检                                                        |
| `STAFFOS_SANDBOX_ORPHAN_SCAN_INTERVAL` | `1h`                                             | 巡检间隔；`0` 关掉后台巡检（`/v1/orphans` 仍可手动调）                                        |
| `STAFFOS_SANDBOX_SNAPSHOT_ENABLED`     | `true`                                           | 关着时两个快照端点回 501，**Agent 编排的保存草稿会整个失败**                                  |
| `STAFFOS_SANDBOX_SNAPSHOT_DIR`         | `/var/lib/staffos-sandbox-gateway/snapshots`     | 归档落盘目录；ref 会比沙箱活得久，这里要能扛住重启                                            |
| `STAFFOS_SANDBOX_SNAPSHOT_MAX_BYTES`   | `2g`                                             | 单个快照上限，超了回 **413**（上游唯一单独处理的状态码）                                      |
| `STAFFOS_SANDBOX_SNAPSHOT_TIMEOUT`     | `30s`                                            | 单次抓取/恢复上限，**必须小于调用方的 35s**                                                   |
| `STAFFOS_SANDBOX_SNAPSHOT_EXCLUDES`    | 空                                               | 额外排除项，gitignore 语法，逗号分隔                                                          |
| `STAFFOS_SANDBOX_RECONCILE_URL`        | 空                                               | Dify 的反向确认端点；空 = 永不自动回收                                                        |
| `STAFFOS_SANDBOX_RECONCILE_TOKEN`      | 空                                               | 与 api 的 `INNER_API_KEY` 相同；配了 URL 就必填                                               |
| `STAFFOS_SANDBOX_RECLAIM`              | `false`                                          | 允许巡检删掉 Dify 已否认的沙箱；没配 URL 时设 `true` 会在启动时报错                           |

## 改这个服务时务必记住的七件事

**1. 沙箱没醒不等于沙箱没了。** 上游 `_is_missing_sandbox` 把 404 以及
`not_found` / `sandbox_expired` / `sandbox_not_found` 这几个 reason 一律翻译成
`BindingLostError`，那是「确认丢失」的语义，Dify 会据此回收用户的 Workspace。
容器还在、只是 paused 或 exited 时必须**等它起来**，起不来回 503。
`TestProxyNeverReports404ForASandboxThatMerelyWillNotWake` 钉的就是这条。

**2. 唤醒要快。** 上游 `acquire()` 拿到连接后立刻跑一条 `test -d` 校验，
`timeout=5.0`。唤醒 + shellctl 起监听 + 跑完命令都得塞进这 5 秒。
所以空闲时**优先 pause**（毫秒级唤醒，tmux 会话和运行中的 job 都活着），
stop 只作为内存压力下的兜底。

**3. 每个沙箱一个 token。** 上游把同一个 `auth_token` 既当网关的 `X-Inner-Api-Key`
又当 shellctl 的 Bearer。网关给每个容器注入独立的随机 `SHELLCTL_AUTH_TOKEN`，
转发时重写 Authorization —— 否则任意一个沙箱的凭据都能驱动其他沙箱的 shellctl。

**4. 只碰自己的容器。** 所有扫描、认领、清理都按 `staffos.sandbox=1` 这个 label 过滤。
去掉这个过滤，一次写错的清理就能删掉同机上别人的容器。

**5. 快照必须读 trailer。** shellctl 的 save 一旦开始发字节，中途失败也只能
`panic(http.ErrAbortHandler)` —— **状态码已经是 200 了**。完整与否只写在 trailer
（`X-Snapshot-Status` / `X-Snapshot-Sha256` / `X-Snapshot-Bytes`）里。不校验就会往盘上
存一个看起来正常、永远恢复不出来的归档。这也是快照客户端手写而不是复用反向代理的唯一原因。

**6. Engine API 不会隐式拉镜像。** `POST /containers/create` 碰上缺失的镜像直接 404，所以
镜像必须在启动时确认好（`EnsureImage`）。拉取那条流又是「先回 200、再在流里报错」——
和第 5 条同一类陷阱，只看状态码就会把一次失败的拉取当成成功，然后每一次创建都报
`no such image`。

**7. 回收只能删 Dify 明确否认的。** 「很久没人碰」永远不足以构成删除的理由。三道闸门
（已在孤儿报告里 + Dify 答了这个 id + 答案是 retired/unknown）缺一不可，答不上来、答漏了、
答了个没见过的状态，这一轮就整份作废、什么都不删。留着一个死容器只费磁盘，删错一个活的
是用户的 Home 没了 —— 这个不对称是这段代码所有设计的依据。

## 已知限制

- **快照默认开启**，需要一个扛得住重启的 `STAFFOS_SANDBOX_SNAPSHOT_DIR`。显式
  `STAFFOS_SANDBOX_SNAPSHOT_ENABLED=false` 时两个端点回 501，上游的保存草稿会 502 ——
  这不是省磁盘的选项，是关掉编排功能。
- **快照存量网关不回收**。快照的生命周期归 Dify（它建、它删）。网关这边没有过期策略，
  理由和下一条一样。盯住 `staffos_sandbox_snapshots` 卷的用量。
- **孤儿容器默认不自动回收**，只被报告（`GET /v1/orphans`，以及定期打进日志）。
  「很久没人碰」区分不了「Dify 删了 Binding 但 `destroy_binding` 没打过来」和「用户休假两周」
  ——那个答案只有 Dify 知道。配上 `STAFFOS_SANDBOX_RECONCILE_URL` 就有了去问的渠道，再加
  `STAFFOS_SANDBOX_RECLAIM=true` 才会真删。**建议先只配 URL 不开 RECLAIM**，用
  `POST /v1/orphans/reclaim`（不带 `?apply=true` 就是空跑）看几轮再决定。
  人工删的话：`docker rm -f staffos-sandbox-<id>` 并删掉 `evsbx-<id>-home` / `evsbx-<id>-work`。
- **一个没有 id label 的容器永远不会被自动回收**，因为没法拿它去问 Dify。它会一直留在
  孤儿报告里等人处理。
- **状态文件丢了不致命**，但会让所有沙箱的空闲计时从网关启动那一刻重新开始，
  孤儿报告里的「已闲置 N 天」也随之归零。
- **不支持 TLS 的远程 daemon**，`DOCKER_HOST` 只认 `unix://` 和 `tcp://`。
- **socket 代理关掉 `IMAGES` 时，启动期的镜像检查会被跳过**（网关只打一条警告）。
  这是支持的形态，但镜像得由运维自己 `docker load` 进去，否则失败要等到第一次创建。
- **Landlock 需要宿主内核 ≥ 5.13**。低于这个版本，容器边界还在，但容器内的路径隔离会退化。

## 安全

网关能创建容器，等价于能提权到宿主 root。

**compose 里默认就走 socket 代理**（`staffos_docker_socket_proxy`，只放行
`containers` / `volumes` / `networks`）。实测：网关用到的八个调用连同启动时的
`GET /_ping` 全部放行，而 `GET /images/json`、`GET /info` 返回 403。

代理单独占一张网（`staffos_docker_api_net`），**沙箱不在这张网上**——实测沙箱里
既解析不到它也连不上。这条边界不能松：沙箱一旦够到 Docker API，就能自己建容器，
这套隔离随即失效。

跨租户的多租场景应该再进一步，把网关放到独立的 docker host 上。详见设计文档 §7。
