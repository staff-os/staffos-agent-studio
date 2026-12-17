# Agent 托管服务对比研究与本工程落地设计

> 调研对象：Claude Managed Agents（Anthropic）、Qoder Cloud Agents、WorkBuddy Managed Agents（腾讯云）。
> 对照物：本仓库（Dify fork + staffos 定制）中已有的 Agent 运行时栈。
> 目的：判断「Agent 托管服务」这个产品形态的行业共识长什么样，本工程离它还差什么，以及要补的东西该怎么补。
>
> **资料边界（重要）**：三份文档的信息密度差别很大。Anthropic 的文档链完整（overview / sessions /
> environments / self-hosted-sandboxes / reference 逐页可查），Qoder 的 API 参考完整但架构说明少，
> 腾讯 WorkBuddy Managed Agents 的公开页面只有产品简介，**没有公开 API、配额、计费与沙箱规格**。
> 因此下文凡涉及 WorkBuddy 的对比项，无公开依据的一律标注「未公开」，不做推断。

---

## 0. 结论先行

1. **三家收敛到了同一套资源模型**：`Agent`（可复用配置：模型 / 系统提示 / 工具 / MCP / 技能）
   × `Environment`（沙箱模板：镜像、依赖、网络策略）× `Session`（一次长期存活的执行实例）
   × `Event`（服务端持久化的事件流，SSE 订阅）。Qoder 的 API 与 Anthropic 几乎逐字段同构，
   腾讯换了名字（`Runtime` + `Manifest` + `Session`）但语义同层。这套四元组可以当作事实标准来对齐。
2. **托管服务的核心不是「能跑 Agent」，而是三件基础设施**：(a) 服务端持有的、可离线续跑的会话状态机；
   (b) 与会话解耦、可按环境模板批量复制的沙箱生命周期；(c) 事件历史的服务端持久化与游标重放。
3. **本工程已经有了这三件事里最难的那一件半**。`dify-agent` 是完整的 Agent harness，
   `shellctl` 是完整的沙箱数据面，`staffos-sandbox-gateway` 是已经跑通端到端的沙箱控制面
   （每 Binding 一容器、pause/stop 分级、Home 快照、孤儿回收）。**隔离能力上，本工程已经站在
   Anthropic「自托管沙箱」那一档**，而且是自己完全掌握的实现，不是别人的托管品。
4. **差的是「服务化」那一层，不是「运行时」那一层**。具体是四条：
   - 执行单元是 `Run`（一次请求一次完结）而不是 `Session`（长期存活、可反复喂事件）；
   - 调度是**进程内 asyncio**，Redis 只记账不排队，进程崩了在跑的 run 就丢了（代码注释里写明了这一点）；
   - 没有 `Environment` 这个一等资源，沙箱规格是部署级 env 变量，不是租户可配的模板；
   - 没有对外的 Agent 托管 API / SDK / Token 体系、没有定时触发与 webhook、没有会话级预算。
5. **落地路径**：不要另起炉灶。按 `Session 化 → 调度持久化 → Environment 资源化 → 开放 API`
   四步走，每一步都能独立交付价值，且都可以做成 `ENTERPRISE_MODE` 下的旁路新增，
   对上游文件的改动面控制在注入点台账可接受的范围内。

---

## 1. 逐个产品解析

### 1.1 Claude Managed Agents（Anthropic）

**定位**：与 Messages API 并列的第二种使用方式。Messages API 给「模型访问」，Managed Agents 给
「Agent harness + 基础设施」——智能体循环、工具执行、运行时、prompt caching、上下文压缩（compaction）
全部由平台提供。目前处于 beta，所有端点需要 `managed-agents-2026-04-01` beta 头
（记忆存储端点例外，用 `agent-memory-2026-07-22`）。

**四个核心概念**

| 概念 | 内容 |
|---|---|
| Agent | 模型、系统提示、工具、MCP 服务器、技能（skills）。**版本化资源**，会话可 pin 到具体 version |
| Environment | 会话运行位置：`type: cloud`（Anthropic 托管沙箱）或 `type: self_hosted`（自己的基础设施） |
| Session | 环境中的一个 Agent 实例，跨多次交互维护对话历史 |
| Events | 应用与智能体之间交换的消息（用户轮次、工具结果、状态更新），**服务端持久化，可完整拉取** |

**会话生命周期**

- `POST /v1/sessions`，必填 `agent` + `environment_id`。`agent` 三种形态：
  ID 字符串（用最新版本）、`{type: "agent", id, version}`（pin 版本）、
  `{type: "agent_with_overrides", ...}`（单会话覆盖 model / system / tools / mcp_servers / skills，
  **覆盖是整体替换而非合并**，且 `model` 不可清空）。
- 两步启动：先创建会话，再 `POST /v1/sessions/{id}/events` 投第一个 `user.message`；
  或者用 `initial_events`（最多 50 个、仅接受 `user.message` 与 `user.define_outcome`、
  请求体 ≤ 32 MB、文件来源的 document 块 ≤ 100 个、**验证全有或全无**）一次调用完成，
  会话直接以 `running` 创建。
- **沙箱在会话创建后立即开始配置**，不等第一个事件——这是为了让首次工具调用不付冷启动代价。
- 会话状态：`running` / `idle`（带 `stop_reason`）/ `rescheduled`（瞬时错误自动重试）/ `terminated`。
- 可中途投 `user.message` 引导，或投 `user.interrupt` 打断当前轮次。
- 会话可 pin `inference_geo` 做数据驻留，可挂 `vault_ids` 让平台代管 MCP 的 OAuth 凭据刷新。

**预算**：创建会话时可带 `budget: {type: "limit", max_list_cost: {amount: "2500", currency: "USD"}}`，
amount 是**字符串形式的美分整数**（规避浮点舍入）。上限在模型请求之间强制执行，跨越上限的那次请求
会先跑完，所以最终成本可能略微超出；触顶后会话进入 idle，`stop_reason = budget_reached`。
**预算只能在创建时附加**，之后可改可删，但不能给创建时没预算的会话补上。

**事件模型**（这是三家里最完整的一份）

- 用户事件：`user.message` / `user.interrupt` / `user.custom_tool_result` /
  `user.tool_confirmation` / `user.define_outcome` / `user.tool_result`（仅 self_hosted）
- 智能体事件：`agent.message` / `agent.thinking`（只是进度信号，不带思考内容）/
  `agent.tool_use` / `agent.tool_result` / `agent.mcp_tool_use` / `agent.mcp_tool_result` /
  `agent.custom_tool_use` / `agent.thread_context_compacted` /
  `agent.thread_message_received` / `agent.thread_message_sent`（多智能体）
- 会话事件：`session.status_running` / `status_idle` / `status_rescheduled` / `status_terminated` /
  `session.deleted` / `session.updated` / `session.error` / `session.usage` /
  `session.thread_created` / `session.thread_status_*`
- Span 事件（可观测性）：`span.model_request_start` / `span.model_request_end`（带 `model_usage` token 计数）/
  `span.outcome_evaluation_start|ongoing|end`
- 事件增量：`event_start` / `event_delta`，**仅流式、永不持久化**，通过 `event_deltas[]` 选择启用

命名约定统一为 `{domain}.{action}`。内容块里可能出现 `{"type": "redacted"}` 占位符，
且带 redacted 块的用户事件会被 400 拒绝。

**云环境**：`config.type = "cloud"`，可声明 `packages`（apt / cargo / gem / go / npm / pip，
按字母序安装，同环境的会话间缓存），`networking` 两档——`unrestricted`（默认，受通用安全阻断列表约束）
与 `limited`（`allowed_hosts` 白名单 + `allow_package_managers` + `allow_mcp_servers` 两个开关）。
生产建议用 `limited`。**每个会话拿到自己独立的沙箱（全新 Linux 容器），会话之间不共享文件系统**；
环境本身不做版本管理。

**自托管沙箱**（与本工程最相关的一节）：编排留在 Anthropic，**工具执行搬到客户自己的基础设施**。
形态是「工作队列 + Environment Worker」：

- 创建 `config: {type: "self_hosted"}` 的环境，在 Console 生成 environment key（**只能在 Console 生成**）。
- 会话被分配到该环境时，Anthropic 把它作为**工作项入队**；客户侧 worker 轮询认领
  （常驻模式 `ant beta:worker poll`，或 webhook 触发模式在 `session.status_run_started` 时唤醒）。
- worker 下载技能、在 workdir 执行工具调用、把结果回传。工具的输入输出**仍然流向 Anthropic 控制面**
  （模型要看见结果才能决定下一步），但文件系统、进程、出网都在客户这边。
- 约定的文件系统布局：`/workspace`（默认工作目录，技能下载到 `<workdir>/skills/<name>/`）、
  `/mnt/memory/<store>/`（记忆存储，worker 认领时创建、会话结束时删除并回传变更）。
- 每会话一沙箱的模式：轮询器用 `--on-work` 派生脚本，脚本从 stdin 的工作项 JSON 里取
  每会话的 `secret`（`ANTHROPIC_WORK_SECRET`），转发进容器；容器停止要留 ≥30s 宽限期
  让记忆上传跑完（Docker 默认 10s 后 SIGKILL，必须调 `--stop-timeout`）。
- worker CLI 关键标志：`--workdir` / `--on-work` / `--unrestricted-paths`（明说「这只是文件工具的防护，
  不是沙箱，不约束 bash」）/ `--max-idle`（默认 60s）/ `--log-format`。
- 已有一批平台方做了适配指南：AWS Lambda MicroVM、Cloudflare、E2B、Fly.io、GKE Agent Sandbox、
  Modal、Vercel 等——**说明「提供 Agent 沙箱」已经是一个独立的基础设施品类**。

**其他**：定时部署（cron 触发会话）、多智能体编排（thread）、记忆存储、MCP 隧道、
define-outcomes（给智能体一个 rubric 去迭代达成）、webhooks。

**限制**：创建类端点 300 req/min，读取类 1200 req/min（按组织）。因为设计上有状态
（会话长跑、服务端存对话历史 + 沙箱状态 + 输出），**不符合零数据保留（ZDR）与 HIPAA BAA**。

---

### 1.2 Qoder Cloud Agents

**定位**：「在完全托管的云沙箱中运行 AI Agent」。核心概念与 Anthropic **逐条同构**：
Agent（可复用配置模板：模型 / 系统提示 / 工具集）、Environment（容器环境：依赖包 + 启动配置）、
Session（执行实例）、Event（实时事件流）。四步流程同样是：定义 Agent → 配置 Environment →
启动 Session → 发消息并用 SSE 收事件。

**API 形态**（前缀 `/api/v1/cloud/`）

| 操作 | 端点 |
|---|---|
| 创建 / 获取 / 列表 / 更新 | `POST /sessions`、`GET /sessions/{id}`、`GET /sessions?limit=20`、`POST /sessions/{id}` |
| 发送事件 / 事件流 / 列事件 | `POST /sessions/{id}/events`、`GET /sessions/{id}/events/stream`、`GET /sessions/{id}/events` |
| 取消 / 归档 / 删除 | `POST /sessions/{id}/cancel`、`POST /sessions/{id}/archive`、`DELETE /sessions/{id}` |

创建会话字段：`agent`（含 id / type / version）、`environment_id`、`title`、`metadata`、
`resources`、`environment_variables`。**`resources` 支持三种挂载：`file`、`github_repository`、
`memory_store`**——这是它相对 Anthropic 文档更显式的一处：仓库挂载是一等公民，指向明确的
代码审查 / 自动生成测试场景。

**状态机**：`idle` ⇄ `running` ⇄ `rescheduling` → `terminated`（终态），
`archived_at` 是旁路标记而非状态。几条硬语义值得抄：

- **向 `running` / `rescheduling` 的 Session 发消息返回 409**（Anthropic 允许中途引导，这里更严格）；
- `cancel` 在 idle 时幂等返回 200，活跃轮次时返回 202、响应体固定 `"status": "canceling"`，
  取消后会话回到 `idle` **仍可复用**；
- 可恢复错误自动重试并进入 `rescheduling`，**客户端不需要重发消息，保持流连接即可**。

**Environment**：`config.type` 取 `cloud` / `self_hosted`；`config.packages`（apt / pip / npm，
支持版本 pin）；**`config.setup_script`**——`/bin/bash -lc` 执行，≤64 KB、10 分钟超时、
非零退出则 Session 启动失败。这一项 Anthropic 云环境没有（那边只有声明式 packages），
对「内网私有依赖、要跑一段初始化」的场景更实用。更新环境不影响已在运行的 Session。

**鉴权**：个人访问令牌（PAT）或服务账号令牌（SAT），走 `Authorization` 头。分页用游标。
支持多 Session 并行、容器沙箱隔离、GitHub 集成、文件上传、持久化记忆、Multiagent 编排。
**计费与硬性配额未在文档中公开。**

---

### 1.3 WorkBuddy Managed Agents（腾讯云）

**定位**：「云端托管的智能体运行服务」（简称 WMA），基于 WorkBuddy Harness 内核，
面向企业 7×24 小时不间断服务，场景是长程任务、在线客服、自动触发。
**它与前两者最大的区别是产品重心在「企业办公助理」而非「开发者 API 平台」**——
文档强调的是「Agent 一键下发至 WorkBuddy 端」，也就是托管运行的智能体要回到企业的办公入口里去用。

**三个核心概念**

| 概念 | 内容 |
|---|---|
| Agent | 完整配置：模型选择、角色定义（系统提示词）、工具技能 |
| **Runtime** | **企业智能体的核心资源**：一个独立的 Agent 运行环境 = 云端沙箱实例 + Agent 配置清单（Manifest）+ 一个或多个 Session |
| Session | 用户与 Agent 之间的完整会话，维护独立的对话历史与上下文 |

注意这里的层级与另外两家**不同**：Anthropic / Qoder 是 `Environment` 与 `Session` 平行（一个环境模板
派生 N 个各自独立的沙箱），而 WorkBuddy 的 `Runtime` 是**沙箱实例 + 配置 + 多个 Session 的聚合体**，
即多个 Session 共享同一个沙箱实例。这更像「一个常驻的企业助理进程」而不是「一次任务一个容器」，
与它 7×24 常驻、跨节点秒级恢复的宣称是自洽的。

**宣称的能力**：云端沙箱 7×24 运行、企业级安全合规（数据云端驻留）、完整生命周期治理、
编排 / 记忆 / 行动 / 管控四层能力、数据持久化、跨节点恢复、秒级恢复。

**未公开**：API 端点、SDK、事件模型、沙箱规格、网络策略、配额与计费细则。
产品目录里 WMA 只有一篇简介，服务状态是「WorkBuddy 企业管理端已提供，腾讯云侧近期上线」。

---

## 2. 横向对比

### 2.1 资源模型

| 维度 | Claude Managed Agents | Qoder Cloud Agents | WorkBuddy MA |
|---|---|---|---|
| Agent 资源 | ✅ 版本化，会话可 pin version，可单会话 overrides | ✅ 含 id / type / version | ✅ 配置清单 Manifest |
| Environment 资源 | ✅ `cloud` / `self_hosted` | ✅ `cloud` / `self_hosted` | ⚠️ 合并进 Runtime |
| Session | ✅ 每会话独立沙箱 | ✅ 每会话独立沙箱 | ⚠️ 多 Session 共享一个 Runtime 沙箱 |
| 事件持久化 | ✅ 服务端完整历史 | ✅ 可列可流 | 未公开 |
| 会话 : 沙箱 | 1:1 | 1:1 | N:1 |

### 2.2 会话语义

| 维度 | Anthropic | Qoder |
|---|---|---|
| 状态枚举 | running / idle / rescheduled / terminated | running / idle / rescheduling / terminated |
| 运行中投消息 | ✅ 允许（用于引导） | ❌ 409 |
| 中断 | `user.interrupt` 事件 | `POST /cancel`（202 / 200 幂等） |
| 自动重试 | `session.status_rescheduled` | `rescheduling`，客户端不需重发 |
| 一次调用启动 | `initial_events`（≤50、≤32MB） | 创建后发事件 |
| 归档 / 删除 | ✅ | ✅ `archived_at` |
| 会话预算 | ✅ `budget.max_list_cost`（标价成本硬上限） | 未公开 |

### 2.3 沙箱与环境

| 维度 | Anthropic cloud | Anthropic self_hosted | Qoder | WorkBuddy |
|---|---|---|---|---|
| 依赖预装 | `packages`（6 种包管理器） | 自备镜像 | `packages`（apt/pip/npm） | 未公开 |
| 初始化脚本 | ❌ | 自备 | ✅ `setup_script`（64KB / 10min） | 未公开 |
| 出网控制 | `unrestricted` / `limited` + allowed_hosts | 客户自己的网络策略 | 未公开细则 | 未公开 |
| 资源挂载 | 文件、GitHub 仓库、记忆存储 | 客户自管 | `file` / `github_repository` / `memory_store` | 未公开 |
| 记忆 | `/mnt/memory/<store>` 平台挂载 | worker 下载 + 回传同步 | memory_store | 「记忆」为四层能力之一 |
| 隔离粒度 | 每会话一容器 | 客户决定（文档给的范式是每会话一容器） | 每会话一容器 | 每 Runtime 一沙箱 |

### 2.4 运维与治理

| 维度 | Anthropic | Qoder | WorkBuddy |
|---|---|---|---|
| 鉴权 | API key + 环境密钥（worker） | PAT / SAT | 企业管理端 |
| 速率限制 | 创建 300/min、读取 1200/min（每组织） | 未公开 | 未公开 |
| 定时触发 | ✅ scheduled deployments（cron） | 文档提到定时任务场景 | ✅「自动触发场景」 |
| Webhook | ✅（含签名校验） | 未公开 | 未公开 |
| 多智能体 | ✅ thread 模型 + 跨线程事件 | ✅ Multiagent 编排 | 未公开 |
| 可观测 | span 事件 + `session.usage` | 事件流 | 未公开 |
| 合规口径 | 有状态，**不支持 ZDR / HIPAA BAA** | 会话隔离在容器沙箱 | 数据云端驻留、企业级合规 |

### 2.5 三家的共识（可以直接当设计约束用）

1. **控制面与数据面必须分离。** 控制面管资源（agent / environment / session）的 CRUD 与状态机；
   数据面管沙箱里的命令执行与文件读写。Anthropic 的 self_hosted 把这条做到了极致：
   控制面在它那儿，数据面在你这儿。
2. **会话是服务端状态机，客户端只是订阅者。** 事件历史持久化在服务端，客户端断线重连靠游标重放，
   不靠自己缓存。
3. **Agent 配置必须版本化，会话必须能 pin 版本。** 否则灰度发布无从谈起。
4. **沙箱生命周期与会话生命周期解耦但对齐。** 环境是模板，沙箱是实例，会话创建即开始 provisioning。
5. **成本必须能在会话粒度封顶。** Anthropic 的 `budget` 是唯一把这条写成一等字段的，
   但它指向的问题（一个失控的 Agent 能烧多少钱）是所有人都有的。

---

## 3. 本工程现状测绘

### 3.1 已有的栈

```
┌──────────────────────────────────────────────────────────────────┐
│ Dify API (api/)                                                  │
│  · models/agent.py      Agent / AgentConfigSnapshot / Revision   │
│                         AgentWorkspace / AgentWorkspaceBinding   │
│                         AgentHomeSnapshot / AgentDebugConversation│
│  · services/agent/      workspace_service（生命周期账本）        │
│                         home_snapshot_service / observability    │
│  · clients/agent_backend/  → 调 dify-agent 的 /runs              │
│  · core/app/apps/agent_app/       Agent App 运行器                │
│  · core/workflow/nodes/agent_v2/  工作流里的 Agent 节点           │
└───────────────────────────┬──────────────────────────────────────┘
                            │ HTTP  POST /runs, SSE /runs/{id}/events/sse
┌───────────────────────────▼──────────────────────────────────────┐
│ agent_backend (dify-agent/)  —— Agent Harness                    │
│  · agenton/          分层编排内核（compositor + layers）         │
│  · layers/           llm / history / output / shell / knowledge  │
│                      dify_plugin / dify_core_tools / ask_human   │
│                      execution_context / user_prompt / runtime   │
│  · server/           /runs  /execution-bindings  /home-snapshots │
│                      /binding-files  /agent-stub                 │
│  · runtime/          run_scheduler（进程内 asyncio）+ runner      │
│                      compaction / event_coalescer / cancellation │
│  · runtime_backend/  local | enterprise | e2b                    │
│  · storage/          RedisRunStore（run 记录 + 事件流，有保留期） │
└───────────────────────────┬──────────────────────────────────────┘
                            │ shellctl HTTP (:5004)
┌───────────────────────────▼──────────────────────────────────────┐
│ 沙箱数据面 dify-agent-runtime/（Go）                             │
│  · shellctl serve    /v1/jobs/run（pty | stdio）/wait /log/tail  │
│                      /input、/v1/snapshot/*（tar+zstd，校验走     │
│                      HTTP trailer）                              │
│  · landlock          容器内路径隔离（需内核 ≥ 5.13）             │
│  · snapshot          Home 归档与恢复                             │
└──────────────────────────────────────────────────────────────────┘
                            ▲
┌───────────────────────────┴──────────────────────────────────────┐
│ staffos-sandbox-gateway/（Go，本 fork 自研，三期已实现）         │
│  控制面 POST/DELETE /v1/sandboxes、/v1/sandboxes/{id}/home-snapshots│
│  数据面 /proxy/*（按 X-Sandbox-Id 反代到容器的 shellctl）        │
│  运维   /v1/orphans、/v1/orphans/reclaim                         │
│  后台   空闲 pause(5m) → stop(30m)、启动时按 label 认领、定期巡检 │
│  隔离   每 Binding 一容器：PID / 文件系统 / 网络 / cgroup 四重    │
└──────────────────────────────────────────────────────────────────┘
```

### 3.2 概念映射

| 三家的概念 | 本工程对应物 | 成熟度 |
|---|---|---|
| Agent | `models.agent.Agent` + `AgentConfigSnapshot` + `AgentConfigRevision` | ✅ **已有版本化**（revision / snapshot / draft 三态齐全），还有 roster / workflow_only 两种 scope |
| Environment | ❌ 无 | 沙箱规格是部署级 env（`STAFFOS_SANDBOX_MEM` / `_CPUS` / `_IMAGE` / `_NETWORK`），不是租户可配资源 |
| Session | ⚠️ 半个：`AgentWorkspaceBinding` 承载持久执行环境与 session_snapshot，`AgentDebugConversation` 承载对话 | 有状态承载物，但**没有统一的 Session 资源与状态机** |
| Event | ⚠️ `RedisRunStore` 的 per-run 事件流，游标 = Redis stream id，SSE 支持 `Last-Event-ID` 重放 | **run 级**已有，缺 **session 级**聚合与长期留存 |
| 沙箱实例 | ✅ `staffos-sandbox-gateway` 管理的容器 | ✅ 成熟，有真实 docker 端到端冒烟 |
| 记忆 | ✅ Home 目录 + `AgentHomeSnapshot`（tar+zstd 归档，可跨沙箱恢复） | ✅ 概念上等价于 memory store，实现更贴近文件系统 |
| 技能 | ✅ 沙箱镜像内置 + `docker/extras/` 离线依赖注入 | ✅ 面向离线部署做过专门处理 |
| 工具 | ✅ Dify 插件体系 / core tools / 知识检索 / MCP（Dify 侧） | ✅ 生态更宽 |
| 自定义工具回调 | ✅ `ask_human` layer + `agent_stub`（沙箱回调宿主要人回答、要文件、要配置） | ✅ 与 `agent.custom_tool_use` + `user.custom_tool_result` 同构 |
| 产物下载 | ✅ `/binding-files`（Binding 文件转 ToolFile） | ✅ |
| 定时触发 | ⚠️ `WorkflowSchedulePlan` / `AppTrigger` / `WorkflowWebhookTrigger` 存在，服务对象是 workflow | 未覆盖「定时跑一个托管 Agent 会话」 |
| 预算 / 配额 | ❌ | 只有 run 级 `agent_run_limit_exceeded` 这一类执行预算 |
| 对外 API / SDK | ❌ | `/runs` 是**内部契约**（单 Bearer token），不是租户级开放 API |

### 3.3 四条实质差距

**差距一：执行单元是 Run，不是 Session。**
`CreateRunRequest` 携带完整 `composition`（每次都要把 llm / history / output / shell 各层配置重新提交），
`on_exit` 默认 suspend 以便返回可续跑的 `session_snapshot`，下一轮由调用方带着 snapshot 再发一个 run。
也就是说**会话状态的所有权在调用方（Dify API）手里**，agent_backend 是无状态执行器。
这与三家「服务端持有会话状态机、客户端只订阅」的模型相反。
后果：任何第三方要用这套能力，必须自己实现续跑逻辑；Agent 也无法在没有调用方在场时继续工作。

**差距二：调度进程内，不可靠。**
`dify-agent/src/dify_agent/runtime/run_scheduler.py` 的模块文档写得很直白：

> The scheduler is intentionally process-local ... Redis remains the durable source for status and
> event streams, but there is no Redis job queue or cross-process handoff. If the process crashes,
> currently active runs are lost until an external operator marks or retries them.

这在「一次对话一次 run、用户在线等结果」的场景里是合理取舍，
但「长时间运行数分钟到数小时的异步任务」正是托管服务的主场景，**进程内调度直接否定了这个场景**。
对比：Anthropic 的 self_hosted 环境本质就是一个工作队列 + 认领语义 + 每会话 secret；
WorkBuddy 明确宣称「跨节点恢复、秒级恢复」。

**差距三：没有 Environment 一等资源。**
沙箱规格全是网关的部署级 env 变量。同一套部署里无法做到「A 租户的 Agent 跑在装了 pandas 的环境，
B 租户跑在装了 JDK 的环境」，也无法按 Agent 声明出网白名单——出网策略是全局一条 Squid 规则。
`runtime_backend` 已经是 `local | enterprise | e2b` 三选一的**部署级**选择，不是资源级选择。

**差距四：没有对外服务面。**
`/runs` 的鉴权是单个 Bearer token（`create_bearer_token_dependency(api_token)`），
定位是「Dify API 内部调 agent_backend」。要做托管服务，缺：租户级 token（对标 PAT / SAT）、
资源 CRUD 端点、速率限制、用量与预算、webhook、SDK。

### 3.4 本工程反过来强于三家的地方（不要丢掉）

1. **沙箱控制面是自己的。** Anthropic 的 self_hosted 只把「工具执行」还给你，编排和会话状态仍在它那儿；
   本工程是全栈自持，满足「数据不出域」的上限更高。
2. **隔离设计已经踩过坑。** 网关设计文档 §3.3 那三条（容器没起来绝不能回 404、唤醒必须挤进 5 秒、
   每沙箱独立 token）是实测得出的，不是照文档推的；pause 优先于 stop 的取舍也有明确依据。
3. **离线部署是一等场景。** `docker/extras/` 的离线 wheelhouse、`-fix` 镜像、
   启动时确认镜像存在（Engine API 不隐式拉镜像）——这些三家都不需要考虑，内网客户必须要。
4. **工具生态更宽。** Dify 插件、知识库检索、工作流节点（`agent_v2`）本来就在，
   三家的工具面基本只有 bash / 文件 / web / MCP。
5. **ask-human 是内建能力。** `ask_human` layer + agent_stub 回调通道已经跑通，
   对应 Anthropic 的 `user.tool_confirmation` / 自定义工具那条线。

---

## 4. 实现路径

总原则三条，与本 fork 既定规矩一致：

- **新增旁路优先于修改上游。** 托管服务是一组新资源、新端点、新表，尽量落在
  `api/staffos/**`、`dify-agent` 新模块、新的 Go 服务里；对上游文件的改动只在必须挂载的地方发生，
  并登记 `docs/staffos/injection-points.md`。
- **一律挂 `ENTERPRISE_MODE` 总开关**，不做逐项配置项。
- **每一期都要能独立上线**，不允许出现「三期做完才有用」的中间态。

### P0：Session 化（把会话状态所有权搬到服务端）

这一期不碰沙箱、不碰调度，只把「会话」变成 agent_backend 的一等资源。

1. 新增 `Session` 资源与状态机（`idle` / `running` / `rescheduling` / `terminated`），
   持久化到 Postgres（新表，不复用 Redis——Redis 的 run 记录有保留期，会话不能有）。
2. 会话持有：`agent_id` + `agent_version`（pin）、`binding_ref`（复用现有 Execution Binding）、
   最新的 `session_snapshot`、累计 usage、metadata。
   **`composition` 从「每次请求携带」改为「从会话上的 Agent 配置快照解析」**，
   请求侧只需要 `{type: "user.message", content: [...]}`。
3. 事件流从 run 级升到会话级：会话事件流是一条按会话 id 组织的追加流，
   每个 run 的事件带 `run_id` 折叠进去。游标仍用 Redis stream id 兼容现有 SSE，
   但**落一份到 Postgres 做长期历史**（Redis 只做热数据与订阅通道）。
4. 事件类型对齐 `{domain}.{action}` 命名：把现有的 `run_started` / `pydantic_ai_event` /
   `run_succeeded` / `run_failed` / `run_cancelled` 映射成
   `session.status_running` / `agent.*` / `session.status_idle(stop_reason)` / `session.error` 等。
   **保留旧 run 端点与旧事件名做兼容层**，Dify API 侧先不改。

> 取舍：运行中投消息按 Qoder 的严格语义先返回 409，不做 Anthropic 的「中途引导」。
> 中途引导要求 harness 支持在 agent loop 内注入用户轮次，那是 agenton 层的改动，留到后面。

**验收**：能用纯 HTTP 建一个会话、连发三轮消息、中途断开 SSE 再用游标续上、拿到完整历史。

### P1：调度持久化（让长任务撑得住）

1. 把 `RunScheduler` 从「进程内 asyncio 注册表」改成「Redis 工作队列 + 租约认领」：
   - 队列项 = `session_id` + `turn_id`；
   - worker 认领时取租约（带 TTL），执行中续租，进程死掉租约过期后**其他进程可重新认领**；
   - 认领时从会话上取 `session_snapshot` 重建 compositor —— 这一步本工程**已经具备**，
     因为 snapshot 续跑本来就是现有协议的一部分，这是 P1 成本低的关键。
2. 会话级 `rescheduling` 状态接上重试：模型侧可恢复错误自动重排队，不需要客户端重发。
3. agent_backend 由单实例变可水平扩：`/runs` 与会话端点无状态化，
   有状态的只剩队列与租约。沙箱侧天然支持——网关本来就按 `sandboxId` 路由，与调用者是谁无关。
4. 沙箱唤醒与租约对齐：认领到工作项后走 `/proxy/*` 会自动唤醒 pause 的容器（网关已有逻辑），
   注意网关 `STAFFOS_SANDBOX_IDLE_STOP` 默认 30 分钟**会杀掉运行中的 job**——
   长任务场景下需要把「有活跃租约的沙箱」排除出 stop 候选，这是网关要加的一条判定。

**验收**：kill -9 掉一个 agent_backend 实例，正在跑的会话在另一个实例上从 snapshot 续上并跑完。

> **落地偏差（已实现，见 `api/staffos/managed/recovery.py`）**
>
> - **队列换成了 Celery，不是自建 Redis Stream 消费组**。理由在 P0 那条一样：本工程
>   已经有 Celery/Postgres/Redis StaffOS Platform，再养一个消费组意味着再养一套投递语义、一套
>   运维面板、一套故障模式。代价是 Celery 的 pending 列表不如 `XREADGROUP` 好查——
>   所以**队列不是事实来源**，`staffos_managed_session_turns` 才是，轮次行带着状态、
>   归属和租约，broker 只运送 id。
> - **租约到期时间在「入队」时就写上，不是「认领」时**。这样「没人在管这个轮次」在两种
>   故障下是同一个判定：投递丢了没人认领，和认领了 worker 死了不再续期。一条
>   `lease_expires_at < now` 的查询同时覆盖两者，恢复路径只有一条。
> - **恢复是重新入队，不是原地重跑**。扫描永远不碰 agent，只把轮次放回 queued 让健康
>   worker 按正常路径认领——这样「同一时刻至多一个 worker 持有一个轮次」仍然只由认领
>   那条 conditional UPDATE 保证，而不是变成恢复路径上的一个特例。
> - **失去租约的 worker 必须闭嘴**。`_finalize` / `_fail` 写回前都再验一次租约归属，验不过
>   就什么都不写：恢复已经把这个轮次交给别人了，掉队的那个把会话标成 idle 会关掉一个
>   其实还在跑的轮次。
> - **第 4 条（沙箱空闲 stop 杀长任务）没有按「执行面加心跳」实现**。重新核过风险面：
>   agent 的工具调用本来就走网关 `/proxy/*`，每次都会刷 `lastSeen`，所以真正的缺口只剩
>   「一整轮里一次沙箱都没碰过、且超过 `STAFFOS_SANDBOX_IDLE_STOP`」这一种。加心跳要在
>   API 侧新引一个网关 HTTP 客户端（base url、token、超时全套配置），那是 P2 扩展网关
>   `spec` 时顺带做的事。**当前的运维缓解**：跑长任务的部署把 `STAFFOS_SANDBOX_IDLE_STOP`
>   调到大于单轮最长预期时长。

### P2：Environment 资源化（沙箱按模板开）

1. 新增 `Environment` 资源：`{name, config: {type: "container", image?, packages?, setup_script?,
   networking: {type, allowed_hosts}}, metadata}`。
   - `image` 白名单制（只允许运维预注册的镜像，不允许租户填任意镜像）；
   - `packages` 与 `setup_script` **二选一起步**，建议先做 `setup_script`（Qoder 那套语义：
     `/bin/bash -lc`、大小上限、超时、非零退出即启动失败），
     因为离线部署下 `packages` 要先解决私有源，而 `setup_script` 可以直接用已有的离线 wheelhouse。
2. 网关侧：`POST /v1/sandboxes` 请求体增加可选的 `spec`（镜像、内存、CPU、pids、网络、出网白名单）。
   **这是对现有网关契约的扩展而非破坏**——上游 `enterprise.py` 只发 `{tenantId, homeSnapshotRef?}`，
   新字段可选，老调用方不受影响。
3. 出网白名单：**已定方案——全局白名单 + environment 级子集校验**（详见 §5.6）。
   对外的字段语义照抄 Anthropic 的 `limited` + `allowed_hosts` + `allow_package_managers` +
   `allow_mcp_servers`，强制点仍是现有那一张共享 Squid，不做按 environment 分实例。
4. 沙箱池：按 environment 维护预热池（provisioning 提前到会话创建时），
   对齐「沙箱在会话创建后立即开始配置」。

**验收**：两个 environment、两种依赖集，同一部署内互不串台；
冷启动到首个工具调用可用的时间有明确数字；
声明了全局集合之外域名的 environment 在创建时被 400 拒绝；
全局集合之外的域名在沙箱内确实不通。

> **落地偏差（已实现）**
>
> - **`packages` 没做，只做了 `setup_script`**，按原计划的建议。脚本在沙箱应答之后、
>   规范布局建好之后跑，非零退出即建 Binding 失败（Qoder 的语义），失败后沙箱被删掉不留
>   残骸。不给它套 `set -eu`——那是运维自己的脚本，shell 选项是它自己的事。
> - **`spec` 里没有出网白名单**。第 3 条已定的方案是全局白名单 + 子集校验，强制点是那张
>   共享 Squid，网关不按 environment 分网络。把 `allowed_hosts` 发给网关等于让接口暗示一
>   个并不存在的控制，所以那一段只到控制面为止。
> - **镜像白名单的空值语义与出网白名单相反**：出网留空＝不限制（那是所有既有部署的现状），
>   镜像留空＝只给默认镜像（从来就没有哪个部署能挑镜像）。两道拦截，控制面写入时一道、
>   网关建沙箱时一道——网关不假设调用方是谁。
> - **预热池只服务「按部署默认值 + 不恢复快照」的请求**。池里那个是用默认镜像、空 Home
>   建的；发给一个指定了镜像或要恢复 Home 的请求，等于给了它一个没要的环境。指定了配额
>   的 Environment 因此享受不到预热——这是取舍，不是遗漏。
> - **池成员靠 label + 状态文件两头认**。Docker 不能给运行中的容器改 label，所以认领时
>   把 owner 写进状态文件，重启后以状态文件为准；只看 label 会把一个已经在用的沙箱退回池里。
> - **冷启动的实测数字没有**：这套要跑起来需要真 Docker daemon 和真沙箱镜像，不在当前
>   环境能做的范围内。池的正确性由单测钉住（领取只领一次、形状不对不领、池成员不被
>   空闲回收也不进 orphan 报告、重启后池与已认领的分得开），**但「快了多少」要部署后实测**。

### P3：开放服务面

1. 租户级 token（对标 PAT / SAT）：`agent_studio` 命名空间下的新表 + 中间件，
   与 Dify 现有 API key 体系并列，不去改上游的鉴权链。
2. 对外端点收敛成一套（下一节给草案），带速率限制（建议直接取 Anthropic 的量级：
   创建类 300/min、读取类 1200/min，按租户）。
3. 会话预算：`budget.max_list_cost`，在模型请求之间判定，触顶进 idle 且
   `stop_reason = budget_reached`。本工程已有 `AgentRunUsage` 与 observability service，
   把它抬到会话维度累计即可。
4. 定时与 webhook：复用已有的 `WorkflowSchedulePlan` / `AppTrigger` 基础设施，
   增加「触发目标 = 托管会话」这一种类型；出站 webhook 带签名。
5. SDK：先只出 Python 与 TypeScript 的薄封装（会话 CRUD + 事件流 + 游标重放），
   不要一上来做 CLI worker。

---

## 5. 总体设计

### 5.1 分层与归属

```
┌─ 控制面（新增，ENTERPRISE_MODE 下启用）─────────────────────────┐
│ Managed Agent Service                                          │
│  资源：Agent(已有) / Environment(新) / Session(新) / Event(升级) │
│  职责：鉴权、配额、状态机、预算、事件历史、定时与 webhook        │
└───────────┬────────────────────────────────────────────────────┘
            │ 入队 turn（Redis Stream + 消费组 + 租约）
┌───────────▼────────────────────────────────────────────────────┐
│ 执行面 agent_backend（可水平扩）                                │
│  认领 turn → 取会话 snapshot → 建 compositor → 跑 agent loop     │
│  → 追加事件 → 落 snapshot/usage → 置会话 idle                    │
└───────────┬────────────────────────────────────────────────────┘
            │ /proxy/*（X-Sandbox-Id）
┌───────────▼────────────────────────────────────────────────────┐
│ 沙箱面 staffos-sandbox-gateway + shellctl（已有，做增量扩展）    │
│  按 environment spec 建容器、预热池、出网白名单、快照、回收      │
└────────────────────────────────────────────────────────────────┘
```

**归属原则**：控制面是唯一的账本（沿用现有 `workspace_service` 的思路——
「Dify API 是生命周期账本，Dify Agent 只执行物理操作」）；
执行面无持久状态；沙箱面只认 id，不认租户业务语义。

### 5.2 数据模型（新增表草案）

```
agent_environments
  id, tenant_id, name, config(jsonb), status(active|archived), created_at, updated_at
  -- config: {type, image_ref, setup_script, networking:{type, allowed_hosts,
  --          allow_package_managers, allow_mcp}, resources:{mem, cpus, pids}}

agent_sessions
  id, tenant_id, agent_id, agent_version, environment_id,
  binding_id(→ agent_workspace_bindings), status, stop_reason,
  title, metadata(jsonb), budget(jsonb|null), usage(jsonb),
  last_snapshot(jsonb|null), archived_at, created_at, updated_at
  index: (tenant_id, status), (tenant_id, agent_id)

agent_session_events
  id(单调游标), session_id, run_id, seq, type, data(jsonb), created_at
  index: (session_id, id)

agent_session_turns          -- 队列的持久镜像，便于排障与重放
  id, session_id, state(queued|claimed|done|failed), lease_owner, lease_expires_at,
  attempt, created_at, updated_at
```

**为什么事件要落 Postgres**：Redis Stream 有 `run_event_stream_max_length` 与
`run_retention_seconds`，托管服务的会话历史不能被裁掉。Redis 继续承担热路径与 pub/sub，
Postgres 承担「完整可拉取」。写入顺序：先 Postgres（拿到单调 id）再 Redis（推流），
SSE 游标用 Postgres 的 id，避免两套游标。

### 5.3 API 契约草案

有意与 Anthropic / Qoder 同构，让熟悉那两套的人零成本迁移；路径前缀用 `/v1/managed/`
以免与 Dify 现有 `/v1` 应用 API 冲突。

```
POST   /v1/managed/environments                 创建环境
GET    /v1/managed/environments                 列表（游标分页）
GET    /v1/managed/environments/{id}
POST   /v1/managed/environments/{id}/archive
DELETE /v1/managed/environments/{id}            仅当无会话引用

POST   /v1/managed/sessions                     {agent, environment_id, title?,
                                                 metadata?, budget?, initial_events?}
GET    /v1/managed/sessions                     列表
GET    /v1/managed/sessions/{id}
POST   /v1/managed/sessions/{id}                更新（title / metadata / budget）
POST   /v1/managed/sessions/{id}/events         发事件（running 时 409）
GET    /v1/managed/sessions/{id}/events         列事件（游标）
GET    /v1/managed/sessions/{id}/events/stream  SSE，支持 Last-Event-ID
POST   /v1/managed/sessions/{id}/cancel         idle→200 幂等；running→202 canceling
POST   /v1/managed/sessions/{id}/archive
DELETE /v1/managed/sessions/{id}

GET    /v1/managed/sessions/{id}/files          列产物（复用 /binding-files）
POST   /v1/managed/sessions/{id}/files/download
```

`agent` 字段三形态与 Anthropic 一致：字符串 id / `{type:"agent", id, version}` /
`{type:"agent_with_overrides", id, version?, model?, system?, tools?}`。
**overrides 采用整体替换语义**，不做合并——合并语义在多层配置下无法自洽，这一点三家都是对的。

**已落地的部分（P3）**：上面这张表除了两处以外都已经开出来了，挂在
`<STAFFOS_API_URL_PREFIX>/v1/managed/` 下（默认即 `/staffos/api/v1/managed/`），
用 workspace token 鉴权，与控制台那套端点共用同一个 service 层和同一份请求模型
（`api/controllers/staffos/managed_schemas.py`），所以两边不会各自漂。

没开的两处，各有原因：

- **`DELETE`**：归档已经覆盖了「让它从列表里消失」这件事，而真删会同时删掉事件历史——
  那份历史就是审计流。要真删得先说清楚保留期与合规口径，那是另一件事。
- **`/files`**：产物走的是已有的 binding-files 那套，把它再包一层之前，
  得先决定会话与 binding 的产物是同一个命名空间还是两个。

**鉴权**：token 在控制台签发（`/console/api/staffos/managed/tokens`，需要 admin 或 owner），
明文只在签发响应里出现一次，库里只存 SHA-256。`Authorization: Bearer <token>`。

**速率限制**：按租户分读写两桶，默认写 300/min、读 1200/min（取 Anthropic 的量级），
Redis 滑动窗口，多副本共用计数。触顶回 429 且带 `Retry-After`。

**定时与 webhook（P3.4）**：另外两组资源，同样两个挂载点共用一个 service 层。

```
POST   /v1/managed/triggers                     建定时触发器
GET    /v1/managed/triggers                     列表（游标分页）
GET    /v1/managed/triggers/{id}
POST   /v1/managed/triggers/{id}                改（改 cron 或时区就按现在重算下次）
DELETE /v1/managed/triggers/{id}

（webhook 只在控制台：/console/api/staffos/managed/webhooks，需要 admin 或 owner）
```

几处刻意的选择：

- **不复用 `workflow_schedule_plans`**。那张表是 `(app_id, node_id)` 唯一键，
  它的 poller 派发的是工作流运行。把会话计划塞进去，等于往一个叫 `app_id` 的列里放
  agent，再教一个上游 poller 认识它没被写来认识的目标。
  **复用的是调度基础设施**——同一套 cron 方言、同一个 `calculate_next_run_at`、
  同样的「先推进再干活」认领模式——不是那张表。
- **每次触发开新会话**。会话既是对话的单位也是预算的单位：往一个会话里追加一年，
  上下文没人裁、预算跨月共用，最后撞上限的那次并不是因为它自己做了什么。
  分开也让「上周二那次跑了什么」变成一个有答案的问题。
- **`next_run_at` 既是计划也是认领**。poller 先把它推到下一次并**提交**，
  然后才去创建任何东西。中间崩掉的代价是漏一次；反过来（先建再推）的代价是循环触发，
  而一串 agent 会话的循环，跟漏一次不是一个量级的错。
  `FOR UPDATE SKIP LOCKED` 保证两个 poller 不会认领同一行。
- **空的 `next_run_at` 就是停用**。开关放在到期时间**里面**，
  这样无论查询别处怎么错，停用的触发器都不可能被捞出来。
  重新启用从现在算，不补跑——补跑几乎从来不是 cron 的本意，对 agent 会话来说还是一笔账。

webhook 这一层刻意做小：

- **它是通知，不是传输通道**。消息里带 `session_id` 和事件游标 `seq`，
  漏了用 `GET .../events?after=<seq-1>` 补回来——事件账本才是事实来源。
  给每个端点再做一套 outbox + 重试台账 + 重放端点，是把账本重写一遍，
  而那个账本 API 本来就对外开着。
- **只发四种会话状态变化**（running / idle / terminated / error）。
  每个 token 都发就成了流而不是通知，而且慢的接收方能把 agent 拖住。
- **签名照 Stripe 那套**：`X-StaffOS-Signature: t=<unix 秒>,v1=<hmac-sha256("<t>.<body>")>`。
  时间戳在被签的串里面，录下来的请求重放不了。body 只序列化一次，
  签的和发的是同一串字节——中间再序列化一次，是签名验不过的经典原因。
- **对外 API 不能注册 webhook**。注册会生成签名密钥并把一个工作区的会话活动
  签名推到调用方指定的地址；能做这件事的 token，就把「读这个工作区的会话」
  变成了「把这个工作区的会话发到任意地址」。所以它留在控制台，跟签发 token 一样要 admin。

**SDK（P3.5）**：`sdks/staffos-managed-python/` 与 `sdks/staffos-managed-typescript/`，
都是薄封装——会话 CRUD + 事件流 + 游标重放，没有 CLI worker。

- **零依赖**。Python 只用标准库（包括读 SSE），TypeScript 只用 `fetch`。
  一个 SDK 硬拖进来一个 HTTP 库，就可能跟调用方自己选的那个打架。
- **返回服务端的 JSON 原样**，不做生成式 model。服务端新加的字段今天就能读到。
- **`follow()` 是唯一有逻辑的方法**：断线重连用的是**它实际吐给调用方的最后一个 `seq`**，
  不是服务端以为发到哪了——所以断在半程既不重也不漏。
  这也是 `seq` 在会话内稠密全序这个设计唯一真正兑现的地方。
- 两个目录都不在 pnpm workspace 里，也不在上游那份 `sdks/README.md` 里，
  所以对上游的改动面是零。

### 5.4 事件模型

对齐 `{domain}.{action}`，并保留本工程特有的两类：

| 类别 | 事件 |
|---|---|
| 用户 | `user.message`、`user.interrupt`、`user.tool_confirmation`、`user.tool_result`（ask-human 的答复） |
| 智能体 | `agent.message`、`agent.thinking`、`agent.tool_use`、`agent.tool_result`、`agent.mcp_tool_use`、`agent.mcp_tool_result`、`agent.thread_context_compacted`（已有 compaction 逻辑，直接接） |
| 会话 | `session.status_running`、`session.status_idle`（带 stop_reason）、`session.status_rescheduling`、`session.status_terminated`、`session.error`、`session.usage`、`session.updated`、`session.deleted` |
| Span | `span.model_request_start` / `span.model_request_end`（带 token 计数，接现有 `AgentRunUsage`） |
| **本工程特有** | `agent.ask_human`（要人回答）、`agent.binding_file_ready`（产物就绪） |

`stop_reason` 至少覆盖：`end_turn`、`max_turns`、`budget_reached`、`interrupted`、`error`。

现有的 `pydantic_ai_event` 是个大口袋（把 pydantic-ai 的流事件原样透出），
**对外 API 不应该暴露它**——在控制面做一次映射，把它拆成 `agent.message` / `agent.tool_use` 等，
内部保留原始事件供排障。这也顺带解耦了对 pydantic-ai 版本的公开依赖。

### 5.5 调度与容错

- **队列**：Redis Stream + 消费组（`XREADGROUP` 天然有 pending 列表，比自建租约表轻）。
  `agent_session_turns` 表作为持久镜像，用于排障、重放与跨 Redis 重建。
- **租约**：认领即 `XCLAIM` 归属，执行中按心跳续期；超时未 ack 的项由巡检重新投递，
  `attempt` 超阈值则 `session.error` + `terminated`。
- **幂等**：turn 有唯一 id，重投时先检查会话最新 snapshot 的 turn 水位，
  已完成的直接 ack 丢弃。现有 `idempotency_key` 字段可以复用到这一层。
- **续跑**：认领时从 `agent_sessions.last_snapshot` 重建。这正是现有协议已经支持的路径
  （`session_snapshot` + 同一 composition），**是本方案成本最低的一环**。
- **取消**：现有 `/runs/{id}/cancel` 已有「持久化取消意图 + owner 进程观察」的实现，
  抬到会话层即可；跨进程取消靠 Redis 的取消意图键 + 执行进程轮询，语义不变。

### 5.6 沙箱与环境

- 网关 `POST /v1/sandboxes` 扩展可选 `spec`：
  `{image, memBytes, nanoCPUs, pidsLimit, networks[], egressProxy, env[]}`。
  未带 `spec` 时行为与今天完全一致（保持对上游 `enterprise.py` 的兼容）。
- **镜像白名单**：`STAFFOS_SANDBOX_IMAGE_ALLOWLIST`，environment 只能引用白名单内的 ref。
  这条是硬要求——允许租户填任意镜像等于把 Docker daemon 交出去。
- **预热池**：按 `(image, spec 指纹)` 维护空闲容器池，会话创建时优先取池，
  取不到再冷建。池容量与 `STAFFOS_SANDBOX_MAX` 共享配额。
- **出网白名单**：采用**全局白名单 + environment 级子集校验**（已决策）。
  - **全局集合**由运维在部署级配置（`STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS`，写进
    `docker/envs/staffos.env.example` 与 `docker/.env.staffos` 模板），落成现有那张共享
    `agent_ssrf_proxy`（Squid）的 ACL。**这是唯一的实际强制点。**
  - **environment 的 `networking.allowed_hosts` 必须是全局集合的子集**，
    控制面在创建/更新环境时校验，超出即 400 并指名越界的那几个域名。
    `allow_package_managers` / `allow_mcp_servers` 同样只能在全局已放行的前提下置 true。
  - **必须说清楚它不是什么**：environment 级的声明不产生网络级隔离。
    A 环境的沙箱在技术上仍然能访问 B 环境声明的域名——只要那个域名在全局集合里，
    共享 Squid 就会放行。这一层的作用是**声明、审计与防误配**，不是租户间的出网隔离。
    任何把它当隔离用的设计（例如「靠它承载不同密级的租户」）都是错的。
  - **补偿手段是检测而非阻断**：Squid access log 里有客户端 IP，沙箱容器 IP 可经网关反查
    `sandboxId` → `session_id` → `environment_id`，凡访问了「在全局集合内、但不在本
    environment 声明内」的域名，记为告警事件并进会话的审计流
    （接 `docs/staffos/outbound-audit.md` 的既有约定）。
  - **升级路径留好**：真需要强隔离时，再做按 environment 一张网络 + 一个 Squid 实例，
    届时只需把沙箱注入的 `HTTP_PROXY` 从全局实例改指到对应实例，
    控制面的字段语义与校验逻辑不变——**所以现在就要把 `allowed_hosts` 存成结构化字段，
    不要只存一个渲染好的 ACL 文本**。
- **长任务保护**：网关的空闲 stop 判定要排除「持有活跃租约」的沙箱。
  实现上最简单的是执行面在跑长 job 时定期打一次轻量 `/proxy/healthz` 刷 `lastSeen`——
  这不需要改网关，只需要执行面加一个心跳。**优先选这个方案。**

### 5.7 安全与多租户

| 面 | 措施 |
|---|---|
| 租户隔离 | 会话/环境/事件全部带 `tenant_id`，查询强制带；沙箱 label 已有 `staffos.sandbox.tenant-id` |
| 沙箱隔离 | 已有：独立容器 + 独立 volume + PID/网络命名空间 + cgroup 限额 + 每沙箱独立 shellctl token |
| Docker API | 已有：只有网关能碰 socket，且生产形态走 docker-socket-proxy；沙箱不在 `staffos_docker_api_net` 上 |
| 出网 | 已有 Squid 强制代理（全局白名单，唯一强制点）；environment 的 `allowed_hosts` 是它的**子集声明**，作用为审计与防误配，**不构成租户间出网隔离**（§5.6） |
| 凭据 | 沙箱内不放任何长期凭据；需要外部服务时走 agent_stub 回调向宿主要，或走 vault 式代管（对标 Anthropic `vault_ids`） |
| 审计 | 事件历史即审计流；`docs/staffos/outbound-audit.md` 已有出网审计约定，接上会话维度 |
| 数据驻留 | 全栈自持，天然满足；`data-scoping.md` 的现有约定继续适用 |

### 5.8 计费与配额

- 计量口径三条：模型 token（已有 `AgentRunUsage`）、沙箱运行时长（网关已有 `lastSeen`/状态机，
  补一个累计运行秒数）、存储（Home 快照字节数，`STAFFOS_SANDBOX_SNAPSHOT_MAX_BYTES` 已有上限）。
- 会话预算按 Anthropic 的语义：字符串整数金额、请求之间判定、可超出一点点、创建时才能附加。
- 租户配额：并发会话数、并发沙箱数（网关 `STAFFOS_SANDBOX_MAX` 已有全局上限，需按租户细分）、
  速率限制。触顶一律返回 429 且带明确 message（网关已有这个习惯，照做）。

### 5.9 与上游的关系（fork 维护成本）

这套设计刻意避开上游热点文件：

| 新增物 | 位置 | 是否碰上游 |
|---|---|---|
| Managed 控制面端点与服务 | `api/staffos/managed/**` + 新表迁移 | 只在蓝图注册处挂一次（已有 `ext_staffos` 这个挂载点，注入点 14） |
| 会话/事件/队列 | `dify-agent` 新模块 `managed/` | 新增，不动 `runs.py` 与 `run_scheduler.py` 的现有路径 |
| 网关 `spec` 扩展 | `staffos-sandbox-gateway/` | 本来就是 fork 自研，无上游 |
| compose 接线 | `docker/docker-compose-template.yaml` | 已有注入点 127，在其基础上追加 |
| 部署开关 | `docker/envs/staffos.env.example` + `docker/.env.staffos` 模板 | 必须同步写进模板 |
| 控制台页面 | `web/staffos/managed/**` + `web/app/(commonLayout)/managed-agents/**` | 前者在企业命名空间里，不占台账；后者是**新开的目录**，上游从不往 `managed-agents/` 里写东西 |
| 主导航入口 | `web/staffos/main-nav-routes.ts` + `main-nav-groups.ts` | 两份都是本 fork 自己的 overlay，上游那份路由数组一个字没动 |

实际新增注入点 1 条（137，那个路由文件），低于预估。前端这一侧一条都没多出来，
原因是入口挂在 `enterpriseModeEnabled()` 上——它早就从 `web/staffos/enterprise-flags.ts` 导出了，
所以既不用动 `web/env.ts`（注入点 5/6/45），也不用动 `web/docker/entrypoint.sh`（注入点 13）。

#### 控制台这一侧

后端先行落地，页面按「谁最先被外部依赖」的顺序补：

| 页面 | 路由 | 状态 |
|---|---|---|
| Token 管理 | `/managed-agents/tokens` | 已落地 |
| Webhook 管理 | `/managed-agents/webhooks` | 已落地 |
| Environment 列表/编辑 | `/managed-agents/environments` | 已落地 |
| 定时触发器 | `/managed-agents/triggers` | 已落地 |
| 会话列表 + 事件流 | `/managed-agents/sessions` | 已落地 |

导航条目 `managed-agents` 高亮整个 `/managed-agents/*` 子树。五页都落地了，
过程中 `main-nav-routes.ts` 一个字没改——页内切换走 `web/staffos/managed/section.tsx`
里的 `SECTION_TABS`，主导航只指向第一页并按整棵子树高亮。

这几页共用三种「看起来都是空表」的状态，它们要求读的人做三件不同的事，所以分别说清楚：
接口 404（`managed_agents_required` 的设计答复，即本部署没开这个功能）、
列表为空（开了但还没建过）、以及请求真的失败了。把后两者混在一起，
一次控制台接口抖动就会被读成「这个工作区一个 Token 都没有」。
列表那一路都走 `silent`，否则 `service/base` 会在那块「本部署没开这个功能」的说明旁边
再弹一个红 toast，跟它自相矛盾。

Environment 页多出来的是**一个结构化表单**，而不是一个 JSON 框。`config` 在服务端是
`environment_spec.py` 里的结构化文档、而且 `extra="forbid"`，写错一个字段名会被拒而不是
被静默接受——所以 JSON 框的代价是把每一次拼写错误都变成一个 400，而且报的是 pydantic 路径
不是某个控件。

这一页还顺手补了一个后端只读端点 `GET /managed/environments/policy`：
它把 `STAFFOS_SANDBOX_IMAGE_ALLOWLIST` 和 `STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS`
这两份部署配置交给前端。没有它，镜像只能是自由文本、主机声明只能提交后才知道对不对——
`validate_against_deployment` 已经在写入时挡住了，但控制台读不到同样两份配置的话，
就只能把 400 原样转述给用户：「这个镜像没登记」，却说不出登记了哪些。
前端的 `hostCoveredBy` 是 `_covered_by` 的移植，**必须是移植而不是简化**：
前导点是 Squid 的 `dstdomain` 后缀语法，拿字符串直接比会把服务端本来会接受的声明判成非法，
那比不校验更糟——读的人会以为一个通的主机不通。两边用同一批用例钉住。

定时触发页有两处判断值得记下来。

**「触发时说什么」是个提示词框，不是事件数组。** `events` 在协议上是任意事件文档的列表，
但 cron 触发器几乎总是只对智能体说一句话。所以表单给的就是那一句。
而如果某个触发器存的**不是**单条纯文本消息，那个框会换成只读展示、
保存时把原文档原样带回去——把任意结构拍扁进一个 textarea，
会悄悄丢掉其余部分，作者要等到某一次跑出来不对才发现。

**金额不过 float。** 服务端把预算存成「以字符串表示的整数分」，
理由它自己的模块里写了。前端 `toMinorUnits` 是在文本上移小数点，
不是 `Number('25.10') * 100`——后者是 2509.9999999999995。

会话页是五页里唯一只读的一页，也是唯一要处理实时流的。三处判断记下来。

**没有「新建会话」按钮，这是故意的。** 会话由集成、定时触发器或一次智能体运行创建，
从管理控制台手工开一个，它不属于任何调用方，事后也没人认领。
这一页回答的是「那件事到底发生了没有」，不是再发起一件。

**事件流用 `fetch` 而不是 `EventSource`。** 断点续传是这条流存在的理由，
而 `EventSource` 在首次连接上设不了 `Last-Event-ID`——只能先漏一遍再靠第二次重连补。
控制台接口本来就是 cookie 鉴权（不是 bearer），所以 `credentials: 'include'` 拿到的是同一份
权限，不用另写一套认证；顺带还拿到了 `AbortSignal`，抽屉可以中途关掉。
帧解析器和传输分开写，是因为这里真正会出的 bug 是解析的：chunk 边界由 TCP 决定，
一帧被切成两段是常态，逐 chunk 独立解析的实现会**静默丢掉**那些事件，而且只在有负载时丢——
也就是正好有人在看的时候。测试就钉这一条。

**重连从「调用方真正留下的那条 seq」续，不是服务端最后发出的那条。**
两者只在连接断在半帧时才不一样，而那正是游标存在的场景：
按服务端的进度续会跳过在途的那几条，从零续则会把已经显示过的再显示一遍。
Python / TS SDK 的 `follow()` 就是这么定的，前端照搬。
服务端自己选的状态码（404、被吊销）不重连——重试五次不会把 404 变成一条流，只会晚五次说出实情。

Webhook 页比 Token 页多一件事：**最近投递**那一栏。一个连着一周返回 500 的 webhook
从外面看跟正常的一模一样，所以那一栏排在配置前面，并且把「还没投递过」和「投过但失败了」
分开——前者要的是等，后者要的是去修自己的接收端。停用做成开关、删除才走二次确认：
前者可逆，后者连签名密钥一起作废。

---

## 6. 风险与取舍

1. **「Session 化」会带来两套执行路径并存一段时间。**
   Agent App / workflow 节点走老的 run 路径，托管服务走新的 session 路径。
   这是可接受的——两者共用同一个 runner 与 compositor，分叉只在调度与状态所有权上。
   但要设一个明确的收敛点：P1 完成后把 Agent App 也切到 session 路径，否则两套会长期漂移。
2. **事件双写（Postgres + Redis）有一致性成本。**
   选择先写 Postgres 再推 Redis，牺牲一点延迟换「历史绝不丢」。
   推 Redis 失败只影响实时订阅者，他们会用游标补齐。
3. **预热池会占住内存。** 网关默认单沙箱 2 GiB，池子大小要保守（建议按 environment 各 1–2 个起步），
   并且池内容器要计入 `STAFFOS_SANDBOX_MAX`。
4. **出网白名单：已决策走「全局白名单 + environment 级子集校验」**（见 §5.6），
   不在这一期做按 environment 分 Squid 实例。**这个取舍是有损的，损在哪儿必须记在明面上**：
   environment 之间没有网络级出网隔离，只有声明、校验与事后审计。
   因此在真正的按租户出网隔离做出来之前，**不要把这套东西用于承载互不信任的租户
   或不同密级的数据**——那种场景下它提供的保证低于它的字面意思。
   风险的兜底是 §5.6 那条「越界访问记为告警并进审计流」，它能发现，不能阻断。
5. **不要照抄 Anthropic 的多智能体与 define-outcomes。** 这两项是产品差异化，
   不是托管服务的地基；在地基没打完之前做它们会显著抬高会话状态机的复杂度。
6. **腾讯那套「多 Session 共享一个 Runtime 沙箱」的模型不建议采纳。**
   它省资源，但把会话之间的隔离退回到进程/目录级别——这正是本 fork 花了三期
   从共享 `local_sandbox` 走出来的那条路，不要走回去。若将来确有常驻助理场景，
   应做成「一个长命 Session + 多个对话线程」，而不是「一个沙箱多个 Session」。

---

## 7. 里程碑与验收

| 期 | 内容 | 验收标准 |
|---|---|---|
| P0 | Session 资源 + 状态机 + 会话级事件历史 | 纯 HTTP 建会话、连发三轮、断流后按游标补齐完整历史；老 run 路径不受影响 |
| P1 | 队列化调度 + 租约 + 跨进程续跑 | `kill -9` 一个执行实例，会话在另一实例续跑完成；长任务不被空闲 stop 杀掉 |
| P2 | Environment 资源 + 网关 spec + 预热池 + 出网白名单（全局 + 子集校验） | 两套环境互不串台；冷启动到首个工具调用可用的时间有实测数字；声明越界的 environment 创建时被 400 拒绝；全局集合外的域名在沙箱内确实不通；越界访问在审计流里能查到 |
| P3 | 租户 token + 速率限制 + 预算 + 定时/webhook + SDK | 第三方仅凭 token 与文档跑通一个定时执行的长任务，并在触顶预算时正确停在 idle |

每期都要配一份对真实 docker 的端到端冒烟（按 `staffos-sandbox-gateway/scripts/smoke.sh` 的标准：
真容器、真命令、真失败路径），以及注入点台账更新 + `scripts/staffos_verify.py` 全绿。

P3 那份是 `scripts/smoke_managed_agents.sh`，跑法：

```bash
BASE=https://studio.example.com ADMIN_EMAIL=... ADMIN_PASSWORD=... ./scripts/smoke_managed_agents.sh
```

它就是上面那条验收标准本身：控制台签一把 token，之后**只用这把 token** 建环境、开会话、
读游标、断点续传、中断、撞预算、让 cron 自己触发一次并跑完，最后把自己建的东西全收干净。
失败路径是真走的，不是断言出来的——未登记的镜像、越界的出网主机、往跑着的会话里发事件、
伪造 `agent.message`、预算已尽、删两次触发器、吊销后的 token，各自必须给出约定的状态码与
`reason`。会话是不是真跑起来了，看账本里有没有 `agent.*` 事件，在部署机上跑还可以加
`SMOKE_DOCKER=1` 直接确认沙箱容器起来了。

**它只在真部署上有意义。** 脚本自身的机械部分（引号、游标翻页、SSE 读取、清理顺序）
已经对着一份按本仓契约写的假服务跑通过，也验过「假服务的游标缺一条事件时这份冒烟会红」；
但那份假服务是照着同一份代码写的，证明不了服务端真这么答——那正是这个脚本要去真机上跑的原因。

---

## 参考

- Claude Managed Agents：overview / sessions / environments / self-hosted-sandboxes / reference
  （`platform.claude.com/docs/zh-CN/managed-agents/*`）
- Qoder Cloud Agents：overview / sessions / environments（`docs.qoder.cn/cloud-agents/*`）
- 腾讯云 WorkBuddy Managed Agents 简介（`cloud.tencent.com/document/product/1831/134407`）
- 本工程：`docs/staffos/sandbox-gateway-design.md`、`staffos-sandbox-gateway/README.md`、
  `dify-agent/docs/dify-agent/`、`api/services/agent/workspace_service.py`、
  `dify-agent/src/dify_agent/runtime/run_scheduler.py`
