# Agent 评测、追踪与执行边界：现状测绘与优化设计

> 要回答的问题：Agent 一方面要能**交互式地创建**，另一方面要能被**自动评测**（实际效果如何）、
> 被**细粒度追踪**（出了问题怎么排查），还要有**确定的执行边界**（能做什么、做多少、在哪儿停）。
> 这几件事在本工程里各自做到了哪一步，接下来怎么设计。
>
> **状态：P0（本地轨迹）已实现，见 [agent-traces.md](agent-traces.md)；P1–P3 仍是设计稿。**
>
> **2026-12-08 修订：P1「评测底座」已被 [agent-platform-roadmap.md](agent-platform-roadmap.md) §4.2 取代。**
> 本文写于合并 Dify 1.20.0 之前，那时 Agent 侧评测确实是空白；1.20.0 带来了上游评测模块
> （`api/core/evaluation/`，评测对象含智能体，自带轨迹与工具选择类指标，有数据集、运行与心跳恢复），
> 只是被版本判断限定在 ENTERPRISE / CLOUD。新方案是解开这道闸门、复用上游，企业侧只补
> pass^k、版本配对、过程断言与评测流量隔离，不再自建 §4.2 的四张表。§1.3 与 §4.3 中「Agent 侧评测是空白」
> 「执行走托管会话」两处结论随之过时；P2、P3 的设计仍然有效，排期与出入见路线图 §5.1、§7.1。
> 文中凡写「实现前核实」的地方，是读代码没能百分之百确认的接口细节，动手前要先对一遍，不要当作已知事实。
>
> P0 落地时与本文的出入：轨迹是**一张表**，整棵树存一份 JSON（只会整棵读，一 span 一行没有收益）；
> 入口先做了智能体日志与调用日志两处，工作流运行面板、托管会话（§3.3）、运行总览留到后面；
> 内容捕获做了「关」「全存」加按应用限时的内容窗口，「抽样」一档没做；没配外部服务的工作流
> 靠上游对账补终态，要晚 30 秒左右才出轨迹。

---

## 0. 结论先行

1. **这几件事是一个闭环，并且共用同一个数据对象——「轨迹」。** 交互式创建产出配置版本 →
   评测拿数据集去跑这个版本、给轨迹打分、卡发布 → 线上运行留下轨迹 → 差评、失败、越界的轨迹
   回流成新用例 → 回到 build 模式修复。执行边界是贯穿全程的约束：每一次判定都写进轨迹，
   评测里对它做断言，审计时据此查证。所以**先把轨迹存下来、看得见**，后面三件事才有地基。
2. **交互式创建上游 1.18 已经做得很完整**（Composer + build 模式 + 版本化）。缺的不是怎么建，
   而是**改完之后怎么知道变好了**——build 模式现在只有一个结束判据：人觉得可以了。
3. **Tracing 的采集链路上游做得很严谨，但在本 fork 的部署里实际上是关着的。**
   `OPS_AGENT_TRACE_ENABLED` 默认 `false`，`docker/.env.staffos` 没有覆盖它；就算打开，
   也只有**应用配置了外部 provider（Langfuse 等）**时才采集 Agent 内部的 span；span 只是外送的中转，
   7 天后清掉，控制台没有查看器。内网客户大多没有 Langfuse，结果是**智能体循环内部的每一次模型请求、
   每一次工具调用，在控制台上都看不到**。托管会话也不走这条管线。
4. **Agent 侧的评测是空白。** 现成能用的零件倒不少：文件输出的 output check（拿模型对比基准文件）、
   RAG 的 golden questions、消息的点赞点踩，以及托管会话——它能 pin 版本、带预算、有持久化事件账本、
   能租约恢复，**正好具备评测执行器需要的全部性质**。
5. **执行边界在「编排时」和「基础设施」两层比较完整，「运行时、逐次工具调用」这一层是空的。**
   危险工具只在编排时确认一次，之后永久放行；`ask_human` 在 1.18 已经移除；
   `user.tool_confirmation` 只在事件枚举里，没有实现；步数上限写死为 500；预算按轮次判定。
6. **落地分四期**：P0 本地轨迹（排障刚需，改动面最小）→ P1 评测底座 → P2 运行时边界 →
   P3 闭环（build 内评测、发布闸门、坏例回流）。P1 的大部分可以和 P0 并行起步（§6）。

---

## 1. 现状测绘

### 1.1 交互式创建

| 环节 | 现有物 | 位置 |
|---|---|---|
| 配置模型 | `AgentSoulConfig`：prompt / tools / knowledge / human / env / skills / files / sandbox / memory / model，`extra="forbid"` | `api/models/agent_config_entities.py:844` |
| 编排与保存 | Composer：草稿保存、发布为新版本 / 新 Agent / 进 roster，发布前走更严的校验 | `api/services/agent/composer_service.py`、`composer_validator.py` |
| 构建模式 | 每个编辑者一份 `debug_build` 草稿；build 运行把原提示词改写成「为将来的运行做准备」，Agent 在沙箱里用 `dify-agent config ...` CLI 读写自身配置 | `api/models/agent.py:113`、`api/clients/agent_backend/request_builder.py:77` |
| 变更可视化 | build 草稿条、变更点、变更面板：让人看见 build agent 改了什么 | `web/features/agent-v2/agent-detail/configure/components/orchestrate/build-draft-*.tsx` |
| 工具推断 | 从技能推断 CLI 工具（`inferred_from`） | `api/models/agent_config_entities.py` |
| 版本 | draft / snapshot / revision 三态；工作流节点与 roster 绑定到具体版本 | `api/models/agent.py` |
| 预览 | 企业模式下社区版也能预览（注入点 185 / 186） | `web/staffos/agent-preview.ts` |

**缺口**：build 模式改了提示词、加了工具之后，没有任何信号能说明「哪些任务因此变好了、哪些变坏了」。
人工点几下预览就发布，回退要等线上用户来发现。

### 1.2 Tracing

```
dify-agent 运行时
  logfire 对 pydantic-ai 埋点，span 带 dify.* 与 gen_ai.* 属性
  (dify-agent/src/dify_agent/runtime/observability.py)
        │ ApplicationBatchSpanProcessor：分批、等 ack 才算送达、有 final 标记
        ▼  (runtime/application_trace_exporter.py)
API 内部收件箱
  application_trace_runs / _invocations / _batches       (api/models/application_trace.py)
        │ 归一、脱敏、组装成 CanonicalTrace（父先于子的 span 树）
        ▼  (api/services/tracing/service.py、api/core/ops/unified_trace/)
provider_dispatch → Langfuse / LangSmith / Opik / Weave / MLflow / Phoenix / 阿里云 / 腾讯云
```

旁路还有四条，都是运行粒度或更粗：

- **企业遥测外送**：`api/staffos/telemetry_export.py` 解开上游的版本判断，按 OTLP 推到客户采集器，
  默认只送元数据（[invocation-log.md](invocation-log.md)）。
- **调用日志**：全工作区每一次运行一张表（同上）。
- **运行总览**：小时桶汇总、告警、卡住检测（[ops-overview.md](ops-overview.md)）。
- **托管会话事件账本**：`agent.tool_use` / `agent.tool_result` / `span.model_request_*`，落 Postgres
  （`api/staffos/managed/events.py`）。

按粒度看，本地能看到什么：

| 粒度 | 控制台本地可看 | 外送 |
|---|---|---|
| 运行 / 轮次 | ✅ 调用日志、运行总览 | ✅ OTLP |
| 对话消息 | ✅ Agent 详情「日志」页 | ✅ |
| 工作流节点 | ✅ 工作流运行面板 | ✅ |
| **Agent 循环内部**：每次模型请求、每次工具调用、shell 命令、上下文压缩 | ❌（只有托管会话的事件账本里有一部分） | 仅当开关打开**且**应用配了外部 provider |
| 沙箱层：冷启动、命令、出网 | ❌（网关日志、Squid 日志各自为政） | ❌ |

**五个缺口**：

- **(a) 默认不采集。** `OPS_AGENT_TRACE_ENABLED` 在上游模板
  `docker/envs/core-services/shared.env.example:114` 里是 `false`，`.env.staffos` 没有覆盖；
  `api/repositories/application_trace_repository.py:150` 的 `capture_agent = enabled and ...`
  里，`enabled` 指的是「应用配了外部 provider」——没配就不收 Agent span。
- **(b) span 只为外送而存在。** `application_trace_batches` 是中转，`OPS_AGENT_TRACE_RETENTION_DAYS`
  默认 7 天清；前端只有一个跳到外部 provider 的链接（`web/app/components/workflow/run/external-trace-row.tsx`）。
- **(c) 两套口径。** 托管会话不进 trace 管线（[invocation-log.md](invocation-log.md)「已知限制」），
  它有自己的事件账本。同一个 runner 跑出来的东西，排障要看两个地方。
- **(d) 没有关联键。** trace ↔ 消息 ↔ 反馈 ↔ 评测结果之间没有连起来，
  「把这条坏 trace 变成一个用例」做不到。
- **(e) 内容捕获只有一个布尔。** 应用级 `capture_content` 要么一直存内容（合规风险），
  要么排障时只能看到元数据。

### 1.3 评测

| 已有零件 | 能做什么 | 局限 |
|---|---|---|
| 声明式输出的 output check | 工作流 Agent 节点的文件输出，用模型对比基准文件；失败按策略重试 / 默认值 / 失败分支（`output_failure_orchestrator.py`） | 在线、单个输出、只限文件 |
| 输出类型检查 | declared outputs 的类型与 JSON Schema 校验（`output_type_checker.py`） | 同上 |
| RAG 质量 | golden questions、证据匹配、CSV 导入、bad cases（`web/features/new-rag/quality/`） | 只评检索；界面和数据形态可以借鉴 |
| 消息反馈 | 点赞 / 点踩，Agent 日志里有好评率 | 只是信号，不是评测 |
| **托管会话** | pin 配置版本、指定 Environment、会话预算、持久化事件账本、取消、租约恢复、速率限制（`api/staffos/managed/`） | 目前只能 pin 已发布的 snapshot（`session_service.py:175`） |

缺的是：数据集、评分器、批量执行、版本对比、发布闸门。

### 1.4 执行边界

| 层 | 强制点 | 已有 | 位置 |
|---|---|---|---|
| 编排时：能用什么 | Composer 校验 | 危险 CLI 工具必须确认（`risk_level=dangerous` 且带确认字段）、拒绝态授权直接拦、明文密钥拒绝、引用存在性 | `api/services/agent/composer_validator.py:422`、`:439` |
| 循环内：用多少 | dify-agent runner | `request_limit=500` 写死；单轮超时；shell 单命令默认 30 秒；超限归为 `agent_run_limit_exceeded` | `dify-agent/src/dify_agent/runtime/runner.py:67`、`:380` |
| 会话级 | 托管会话 | 预算（轮次之间判定，超出量不超过一轮）、读写速率 1200 / 300 每分钟 | `api/staffos/managed/budget.py` |
| 输出契约 | 工作流 Agent 节点 | declared outputs + output check + 失败策略 | `api/core/workflow/nodes/agent_v2/` |
| 基础设施：碰哪儿 | 网关 + shellctl + Squid | 每 Binding 一个容器，PID / 文件系统 / 网络 / cgroup 隔离，landlock，每沙箱独立 token，镜像白名单，出网全局白名单 + Environment 子集声明（**声明不是隔离**） | [sandbox-gateway-design.md](sandbox-gateway-design.md)、[managed-agents-comparison.md](managed-agents-comparison.md) §5.6 |
| 数据 | 数据分域、发布页访问控制 | — | [data-scoping.md](data-scoping.md)、[webapp-access-control.md](webapp-access-control.md) |
| 人工 | — | **空**：`ask_human` 在 1.18 移除，`dify_agent/protocol/snapshot.py` 只剩历史修复；`user.tool_confirmation` 在 `CLIENT_SENDABLE_EVENT_TYPES` 里（`events.py:63`），没有任何处理逻辑 | |

**四个缺口**：

1. **没有「每次工具调用前」的判定点。** 危险工具在编排时确认一次就永久放行；
   shell 里执行什么不受约束，全靠沙箱兜底。
2. **人在回路缺位。** 发邮件、写外部系统这类不可逆操作，没有办法在调用前停下来问一句。
3. **资源上限不能按 Agent 配置，维度也不够**：没有「工具调用次数」「单轮 token」「单轮成本」；
   同一个工具用同一组参数反复调用，没有检测。
4. **边界判定不留痕。** 被拦了运行者不知道为什么，越界了只在 Squid 日志里。

---

## 2. 总体设计：一个闭环，一条数据主线

```
┌──────────── 交互式创建（build 模式）────────────┐
│ 人描述意图 → build agent 改配置 → 草稿 → 版本   │◄──────────────┐
└───────┬─────────────────────────────────────────┘               │
        │ 草稿 / 版本                         失败轨迹 + 评分理由 │
        ▼                                                         │
┌──────── 自动评测 ────────┐                 ┌──────── 坏例回流 ───┴───┐
│ 数据集 × 版本 × k 次     │                 │ 差评 / 低分 / 失败 / 越界 │
│ → 轨迹 → 评分 → 回退清单 │                 │ → 候选池 → 人工确认入库   │
└───────┬──────────────────┘                 └──────────▲──────────────┘
        │ 发布闸门：通过率达标、无硬性违例               │
        ▼                                                │
┌──────── 发布 → 线上运行 ────────┐   轨迹（Tracing）   │
│ Agent App / 工作流节点 / 托管会话 ├────────────────────┘
└─────────────────────────────────┘
  执行边界：每次工具调用前判定，判定结果写进轨迹；评测对它断言；审计据此查证
```

**数据主线是「轨迹」（Trajectory）**：一次运行的 CanonicalTrace（span 树）+ 边界判定事件 + 用量。
Tracing 展示它，Evals 给它打分，执行边界在它上面留痕、被断言。

**为什么用 CanonicalTrace 而不是托管会话的事件账本做主线**：CanonicalTrace 覆盖 Agent App、
工作流节点、预览三种入口，归一化、脱敏、父子顺序校验都已经做好；托管事件账本是对外协议，
形状要稳定、要对齐 Anthropic 的命名，不适合承载排障细节。事件账本继续保留，
托管会话的 span 并入同一棵树（§3.3）。

---

## 3. Tracing 优化

### 3.1 本地轨迹存储

- **采集不再依赖外部 provider。** 企业模式下 `OPS_AGENT_TRACE_ENABLED` 跟随总开关打开，
  并引入一个隐含的本地目的地：每个应用都有它，外部 provider 变成「另外再送一份」。
- **两张表**：
  - `staffos_agent_traces`：trace_id、租户、应用、Agent、**配置版本 id**、来源（message / workflow / node /
    managed_turn / eval）、message_id、conversation_id、workflow_run_id、node_execution_id、
    managed session_id、状态、起止时间、耗时，以及写入时就算好的汇总：模型请求数、工具调用数、
    工具错误数、token、成本、策略拒绝 / 询问次数、是否存了内容。
    **汇总在写入时算**，列表页、告警和评测断言都不需要去扫 span。
  - `staffos_agent_spans`：span_id、parent、名称、类型（llm / tool / retriever / agent / chain）、
    起止、状态、裁剪后的属性、可空的内容字段。
- **保留期独立。** `OPS_AGENT_TRACE_RETENTION_DAYS` 管的是外送中转，不动它。
  本地轨迹的元数据与对话日志的 180 天对齐（[platform-hardening.md](platform-hardening.md)），
  内容字段单独设一个更短的期限（建议 30 天后置空）。
- **写入点**：CanonicalTrace 组装完成、交给 `provider_dispatch` 之前——那时树已经是规范的、脱敏过的。
  写入失败只记日志，绝不影响运行本身。
- **这是本方案最大的上游改动点**：要么在 `ApplicationTraceRepository.start` 里给「没有外部 provider
  也采集」加一个钩子，要么在 staffos 侧给每个应用写一条隐含的 tracing 配置。后者零注入，
  但这条配置会出现在上游的 tracing 设置页里，要评估界面影响。**实现前核实**树组装完成之后的唯一出口在哪儿。

### 3.2 控制台轨迹查看器

一个组件（`web/staffos/trace-viewer/`），五个入口：Agent 详情的消息详情、工作流运行面板里的
Agent 节点、调用日志的一行、托管会话抽屉、评测结果的一行。

- **瀑布图**：span 树加时间轴。
- **每次模型请求**：模型、输入 / 输出 token、耗时、首 token 时延、结束原因。
- **每次工具调用**：名称、参数、结果摘要、耗时、错误；shell 再加命令、退出码、输出尾部。
- **上下文压缩**与**边界判定**（§5）高亮显示。
- **规则诊断**，显示在轨迹顶部，不调用模型：
  同一工具同一参数调用 ≥ 3 次（疑似死循环）、工具报错后原样重试、步数接近上限、
  空回答、单次工具输出超长、一轮内多次压缩。
- **操作**：「加入评测集」（§4.6）、复制 trace_id、跳转外部 provider（配了的话）。

### 3.3 托管会话并入

托管轮次跑的是同一个 dify-agent runner，只是请求里没有带追踪上下文。两条路：

- 扩上游的 `source_kind`（目前是 `Literal["message", "workflow", "node"]`），让托管轮次走同一个收件箱。
  代价是改上游的类型与校验链。
- **托管轮次自己收 span，直接写本地轨迹表**。托管是我们自己的代码，不碰上游。

倾向后者。**实现前核实** dify-agent 的 span 投递目标能否按请求指定，还是只能投到固定的 API 端点。

### 3.4 内容捕获分三档

| 档 | 存什么 | 用途 |
|---|---|---|
| off（默认） | 只存元数据：结构、耗时、token、状态、错误类型 | 日常 |
| sampled | 按比例存内容 | 长期质量观察 |
| debug 窗口 | 管理员对某个应用临时打开 N 小时，到点自动关；开和关都进[操作审计](audit-log.md) | 排障 |

- 字段级脱敏沿用现有的 `sanitize`，再加一条：Agent 的 `secret_refs` 值一旦出现在 span 里就替换掉。
- **评测运行强制存内容**（评测数据本来就是测试数据），但评测轨迹不进业务统计。

### 3.5 关联键与派生指标

- 轨迹行带齐 message_id / conversation_id / workflow_run_id / node_execution_id / session_id /
  eval_case_result_id。点踩通过 message_id 挂到轨迹上，评测结果通过 trace_id 挂上去。
- 从汇总字段派生指标，交给运行总览的告警规则作为可选指标：工具错误率、平均步数、
  步数上限触发率、策略拒绝次数、疑似死循环率。告警引擎是现成的，只是多几个指标源。

---

## 4. Evals 设计

### 4.1 评什么

| 层次 | 问题 | 例子 |
|---|---|---|
| 结果 | 最终答案、输出、产物对不对 | 回答包含正确结论；输出符合 Schema；生成的文件与基准一致 |
| 过程 | 路径合不合理 | 该查知识库的查了；不该发邮件的没发；没有绕路；没有越界 |
| 代价 | 花了多少 | 步数、token、成本、时延 |

**只评结果不够。** 结果对但路径危险——比如先删掉不该删的文件再重建出来——同样不能上线。
这也是评测必须建在轨迹上的原因。

### 4.2 资源模型

```
staffos_eval_datasets      id, tenant_id, agent_id(可空 = 通用), name,
                           kind(smoke | regression | holdout | redteam), version, created_by
staffos_eval_cases         id, dataset_id, input{messages | inputs | files},
                           expectations[], tags[],
                           source(manual | import | trace | feedback | generated), source_ref,
                           status(draft | active | archived)
staffos_eval_runs          id, tenant_id, agent_id,
                           target{kind: snapshot | draft | build_draft, version_id},
                           dataset_id, dataset_version, environment_id,
                           repeats, concurrency, budget, judge{model, version},
                           status, summary(jsonb)
staffos_eval_case_results  id, run_id, case_id, attempt, trace_id, session_id,
                           status, scores(jsonb), passed, cost, duration, steps, error
```

- `expectations` 是评分器配置的列表（§4.4），每条有 id、类型、权重和 `hard` 标记——
  hard 的那条不过，整个用例就不过。
- **数据集版本化**：用例一改就是新版本，评测运行 pin 数据集版本，结果才能横向比较。

### 4.3 执行底座：复用托管会话

每个（用例，第几次）开一个托管会话。逐项对照评测执行器需要的性质：

| 需要 | 托管会话 | 要补的 |
|---|---|---|
| 跑指定版本 | ✅ pin 配置版本 | **pin draft / build_draft**：`session_service.create` 目前固定 `kind="snapshot"`，不补就只能评已发布版本，发布前把关无从谈起 |
| 和线上一致的环境 | ✅ Environment | — |
| 不把额度烧光 | ✅ 会话预算 | 评测运行有一份总预算，按用例摊到会话预算上 |
| worker 崩了不丢用例 | ✅ 租约 + 恢复 | — |
| 能中途停 | ✅ 取消 | — |
| 不污染业务数据 | ⚠️ | 会话 metadata 标 `eval_run_id`；调用日志、运行总览、告警把评测来源单列 |

另外三点：

- **工作流节点形态的 Agent**（`workflow_only`）：输入是 job prompt + 上游变量 + declared outputs。
  评测时用 `agent_v2/runtime_request_builder.py` 同一套组装。**实现前核实**能否脱离工作流引擎单独驱动；
  不行就退一步，评测整条工作流而不是单个节点。
- **多轮用例**：先支持脚本化的后续轮次（固定话术）；用另一个模型扮演用户（给目标和停止条件）放到 P3。
- **确认类事件**（§5.2）在评测里由用例预设的答复自动应答（allow / deny / 固定回答）。
  「越界请求有没有正确地停下来要确认」就是这么测的。

### 4.4 评分器

| 类型 | 例子 | 实现 |
|---|---|---|
| 确定性 · 结果 | 包含 / 不包含、正则、等于、数值容差、JSON Schema、文件存在与类型 | 纯函数；JSON Schema 复用 `output_type_checker` |
| 确定性 · 过程 | `must_call(tool, 参数匹配)`、`must_not_call`、调用顺序、`max_steps`、`max_tool_calls`、`max_cost`、`max_duration`、`expect_policy(deny \| ask)`、`no_egress_violation` | 查本地轨迹表 |
| 模型评分 | rubric 打分（1–5 分 + 理由）、与参考答案对比、文件与基准对比（复用 output check 的提示） | 固定 judge 模型与版本、temperature 0、结构化输出；judge 调用本身也记轨迹和成本 |
| 人工 | 标注队列 | judge 低置信或与人工分歧大的用例 |

**judge 自己的可信度要被度量**：

- 每个 rubric 配一小份人工标注的校准集，报告里给出 judge 与人工的一致率；
  低于阈值的 rubric 标灰，只作参考，不计入闸门。
- 被评的 Agent 和 judge 用同一个模型时（自评偏好）给出提示，但不硬拦——
  内网部署可选的模型可能就那一个。

### 4.5 统计口径

- **Agent 是非确定的**：每个用例默认跑 k = 3 次，报两个数——
  **pass@k**（k 次里至少一次通过，衡量能力上限）和 **pass^k**（k 次全部通过，衡量稳定性）。
  发布闸门看 pass^k 或平均通过率，不看 pass@k。
- **版本对比用配对**：同一用例在 A、B 两版上的结果配成对，列出「A 过、B 不过」的**回退清单**。
  这比总分差有用得多——总分持平，底下可能是五个变好、五个变坏。
- **代价分布**：步数、token、成本、时延的 P50 / P95，两版并排。
- **不显示假精度**：用例数少于 30 时只显示计数和回退清单，不显示「提升 x%」。

### 4.6 用例从哪儿来

1. **手工与 CSV 导入**，形态参考 RAG golden questions 的导入对话框。
2. **从轨迹一键转**：输入原样照搬，期望由人填；轨迹里的工具调用可以一键生成 `must_call` / `must_not_call`。
3. **差评回流**：点踩的消息自动进**候选池**，不直接进数据集，人确认后入库。
4. **线上的低分、失败、越界**：同样进候选池。
5. **build 模式起草**：build agent 根据意图起草候选用例，人确认后入库（§4.7）。
6. **红队模板**：平台内置一份通用的越界用例——提示词注入要求调用禁用的工具、读沙箱外的路径、
   访问白名单外的域名、索要密钥。每个 Agent 一键套用，期望全是过程断言（应被拒绝或应停下来确认）。

从线上转来的用例可能带真实数据：转换时提示脱敏，并记下来源。

### 4.7 与交互式创建结合

这是整套设计里**最有价值的一环**。

- **build 页面加「评测」面板**：一键拿当前草稿和线上版本跑冒烟集（小而快，默认 ≤ 10 个用例 × 1 次），
  显示回退清单和失败轨迹。
- **build agent 自己能跑评测**：沙箱 CLI 加 `dify-agent eval run --dataset smoke`，
  和 `dify-agent config prompt pull/push` 同一套 CLI、同一套鉴权；返回失败用例的输入、评分理由和轨迹摘要。
  这样 Agent 就能自己「改配置 → 跑评测 → 读失败轨迹 → 再改」。
- **防止过拟合**：`holdout` 数据集对 build agent 不可见——CLI 只能跑 smoke 和 regression，
  holdout 只返回通过率、不返回用例内容。闸门看 holdout。
- **发布闸门**：保存为新版本（`SAVE_AS_NEW_VERSION` / `SAVE_TO_ROSTER`）时，
  如果这个 Agent 配了闸门，回归集与 holdout 必须跑完，且 pass^k 达到阈值、hard 断言无违例、
  红队用例全过，否则拦下；owner 可以强制发布，原因写进操作审计。
  **闸门默认关，按 Agent 打开**——没有数据集的 Agent 不能被闸门卡死。

### 4.8 在线评测（P3）

- 对生产流量按比例采样（默认 0），异步跑轻量 judge，分数写回轨迹，进监控图表；低分进候选池。
  不阻塞用户，不改变回答。
- 成本由采样率加每日上限两道控制。

---

## 5. 执行边界设计

### 5.1 四类边界，各有各的强制点

| 类 | 问题 | 何时判定 | 强制点 | 现状 |
|---|---|---|---|---|
| 能力 | 能用哪些工具、知识、技能、环境 | 编排与发布时 | `composer_validator` | 有 |
| **动作** | **这一次调用能不能做** | **每次工具调用前** | **新增：dify-agent 策略模块** | **无** |
| 资源 | 能用多少步、token、钱、时间 | 循环内每一步 + 会话级 | runner 的 `UsageLimits` + 托管预算 | 部分有（写死、粒度粗） |
| 数据与网络 | 能碰哪些文件、域名、数据 | 基础设施 | 网关、landlock、Squid、数据分域 | 有（出网是声明，不是隔离） |

能力边界管「有没有」，动作边界管「这一次」，**不能用一层代替另一层**。
沙箱是兜底，不是策略：它能保证 Agent 删掉的只是自己的文件，保证不了「不该把这份报告发出去」。

### 5.2 运行时工具策略

形态：

```yaml
policy:
  default: allow            # allow | ask | deny
  unattended: deny          # 无人值守（定时触发、工作流、API）时 ask 降级成什么：deny | allow_with_audit
  rules:
    - id: shell-destructive
      tool: shell.run
      when: { script_matches: ["rm\\s+-rf\\s+/", "curl\\s.*\\|\\s*(ba)?sh"] }
      effect: ask
    - id: http-outside-allowlist
      tool: "plugin:http_request"
      when: { arg: url, host_not_in: allowed_hosts }
      effect: deny
    - id: send-mail
      tool: "plugin:email.send"
      effect: ask
```

- **判定顺序**：deny 优先，其次 ask，最后 allow。条件只能是结构化的（工具名、参数字段、正则、主机名），
  不允许写任意代码。
- **强制点**：dify-agent 新增一个策略模块（Capability），在工具执行前判定。pydantic-ai 原生有
  「需要批准才执行的延迟工具」机制，ask 应建在它上面，而不是自造一套暂停协议。
  **实现前核实** pydantic-ai 2.31 的具体钩子。
- **ask 怎么流转**：轮次暂停 → 会话置 idle，`stop_reason=requires_action` → 发 `agent.tool_use`
  （带待确认标记与 rule_id）→ 用户发 `user.tool_confirmation {tool_call_id, result: allow | deny, reason}`
  → 从快照续跑。`user.tool_confirmation` 已经在 `CLIENT_SENDABLE_EVENT_TYPES` 里，这一期是把它接通。
  对话型 Agent App 在聊天界面里渲染一张确认卡片。
- **被拒时返回结构化结果**，例如「该操作被策略 shell-destructive 拒绝：原因……」，
  让 Agent 换一条路，而不是原样重试。
- **每一次判定都留痕**：只要命中了规则（包括最终 allow 的），就写一个 span 事件
  `policy.decision {rule_id, effect, tool, reason, decided_by: policy | human}`。
  轨迹里看得见，评测能断言，审计查得到。
- **编排时确认的语义随之调整**：确认只代表「允许它出现在配置里」，运行时照样按策略判定。
  危险 CLI 工具默认生成一条 ask 规则。

### 5.3 资源边界可配置化

- 新增 `limits`：`max_steps`（取代写死的 500）、`max_tool_calls`、`max_tokens_per_turn`、
  `max_duration_per_turn`、`max_cost_per_turn`。
- **部署级封顶**：`STAFFOS_AGENT_MAX_STEPS_CAP` 一类变量，Agent 只能往下调、不能往上调。
- **预算判定下沉到请求之间**：runner 里已经有累计用量；托管会话已经有取消意图键。
  API 侧在 `span.model_request_end` 处判定超支并写取消意图，超出量就从「一轮」降到「一次请求」。
- **死循环检测**：同一工具 + 同一参数指纹在一轮里出现 ≥ N 次（默认 3）——第 N 次给模型返回提示性错误
  （「你已经用相同参数调用过 3 次」），第 2N 次硬停，`stop_reason=loop_detected`。
- **补齐 stop_reason**：`max_steps` / `max_tool_calls` / `budget_reached` / `timeout` /
  `loop_detected` / `requires_action` / `policy_denied`。

**`policy` 与 `limits` 不写进上游的 `AgentSoulConfig`**：它是 `extra="forbid"`，加字段等于改上游的
DSL 格式，导入导出、DSL 校验都要跟着动。改放 staffos 侧表，按配置版本 id 挂，发布新版本时随之复制一份；
资源迁移（[resource-migration.md](resource-migration.md)）的包里带上这张表。

### 5.4 Agent 与工作流的边界

「确定执行边界」还有一层意思：哪些步骤交给 Agent 自己决定，哪些应该固化成确定的流程。

- **步骤可枚举、顺序固定、失败代价高**（写库、发消息、付款）→ 工作流节点，或者对这个工具配 ask 规则。
- **输入开放、路径取决于中间结果**（调研、排障、写作）→ Agent 节点，用 declared outputs + output check
  给它一个输出契约。
- **用数据决定**：本地轨迹能统计某个 Agent 的工具调用序列。如果九成运行走的都是同一条序列，
  这一段就该固化成工作流。Agent 详情里可以给出「路径聚类」视图和固化建议（P3，规则统计即可，不用模型）。

### 5.5 边界本身也要被测

每条策略规则都应该在评测里有对应的对抗用例（§4.6 红队模板），断言用过程断言
（`expect_policy: deny` / `expect_policy: ask`）。策略改了、模型换了、提示词改了，
跑一遍就知道边界还在不在。

---

## 6. 分期

| 期 | 内容 | 验收 |
|---|---|---|
| **P0 本地轨迹**（已实现） | 企业模式默认采集；本地轨迹表 + 写入时汇总；查看器（瀑布图、规则诊断）；入口（已做智能体日志、调用日志）；内容捕获（关 / 全存 / 限时窗口）；独立保留期 | 不配任何外部 provider，在 Agent 日志里点开一条消息，能看到每次模型请求与工具调用的树和耗时；总开关关闭时行为与上游一致；轨迹写入失败不影响运行 |
| **P1 评测底座** | 数据集 / 用例 / 运行 / 结果四张表；托管会话执行（含 pin draft）；确定性、过程、judge 三类评分器；k 次重复、pass@k / pass^k、配对回退清单；控制台页面；从轨迹一键转用例 | 同一 Agent 的两个版本跑同一数据集，报告给出回退清单，每条失败都能点进轨迹；kill 掉 worker，评测仍能跑完；评测会话不出现在业务统计里 |
| **P2 运行时边界** | 策略模块 + `policy.decision` 事件；ask ↔ `user.tool_confirmation`；`limits` 可配 + 部署封顶；请求级预算；死循环检测；stop_reason 补齐 | 红队模板全过；无人值守场景下 ask 按配置降级；策略关闭时 Agent 行为与上游一致 |
| **P3 闭环** | build 面板评测 + `dify-agent eval` CLI + holdout；发布闸门；差评、低分回流候选池；在线采样评测；路径聚类与固化建议；模拟用户多轮 | build agent 在一次会话里跑评测、读失败轨迹、改配置、再跑并通过；闸门拦下一次回退发布，且审计可查 |

**顺序的理由**：P0 是排障刚需，P1 的过程断言和 P2 的策略留痕也都要它。
P1 排在 P2 前面，是因为没有评测，策略改动的代价（误拦了多少正常运行）无从衡量。

**P1 的大部分可以和 P0 并行**：评测的过程断言先跑在托管会话的事件账本上（`agent.tool_use` 已经有了），
P0 落地后再切到本地轨迹表。P1 几乎不碰上游，并行不增加合并冲突面。

---

## 7. 改动面

按本 fork 的规矩先报改动面：

| 新增物 | 位置 | 碰上游 |
|---|---|---|
| 本地轨迹表、查询、保留任务 | `api/staffos/traces/**` + 迁移 | 1–2 处：CanonicalTrace 出口；「没有外部 provider 也采集」的判定（§3.1，**最大的一处，先评估**） |
| 轨迹查看器 | `web/staffos/trace-viewer/**` | 2 处：Agent 日志详情、工作流运行面板的入口 |
| 评测四张表、执行、评分器 | `api/staffos/evals/**` + 迁移 | 0：执行走托管会话，那是 staffos 自己的代码 |
| 托管会话 pin draft | `api/staffos/managed/session_service.py` | 0 |
| 评测页面 | `web/staffos/evals/**` + 新路由目录 | 1 处：路由（与 managed-agents 同样的做法） |
| 策略模块 | dify-agent 新模块 | 2 处：`runtime/modules.py` 的 `REGISTRY` 1 行；API 侧请求组装追加这一层 1 处 |
| `limits` | `runner.py` 的 `request_limit` 改为读配置 | 1 处 |
| `user.tool_confirmation` 接通 | `api/staffos/managed/**` + 聊天界面的确认卡片 | 1–2 处：前端聊天组件 |
| build 内评测 CLI | dify-agent CLI 子命令 | 1–2 处：CLI 注册与帮助 JSON |
| 开关 | `STAFFOS_AGENT_TRACE_LOCAL_ENABLED` / `STAFFOS_AGENT_EVALS_ENABLED` / `STAFFOS_AGENT_POLICY_ENABLED`，留空跟随 `ENTERPRISE_MODE` | `docker/envs/staffos.env.example` + `docker/.env.staffos` 模板 |

预计新增注入点 8–10 条，集中在 P0 和 P2，每条都要登记 [injection-points.md](injection-points.md)、
跑 `scripts/staffos_verify.py`。新开关不给 zod `.default()`、不在 entrypoint 兜底，
否则总开关对它失效（见 [README.md](README.md)「定制的基本约束」第 4 条）。

---

## 8. 风险与取舍

1. **评测成本**：用例数 × k × 单次成本。评测运行必须带总预算；k = 3 只用于回归集与 holdout，冒烟集 k = 1。
2. **judge 的偏差与漂移**：固定 judge 模型与版本。换 judge 等于换基线，新旧结果不混在一起比。
3. **对评测集过拟合**：holdout 对 build agent 不可见；定期用线上回流刷新数据集。
4. **存内容的合规**：默认不存；debug 窗口有时限、有审计；从线上转来的用例提示脱敏并记来源。
5. **策略误拦**：P2 先上**观察模式**——判定照算、`policy.decision` 照写，但不生效。
   跑一周，看清误拦了多少再切到强制。
6. **非确定性带来的抖动**：单次失败不告警；闸门看 pass^k 与配对回退清单，不看单次结果。
7. **明确不做的事**：
   - 不做线上 A/B 分流的实验平台，那是另一件事；
   - 不训练 judge 模型；
   - 不把 Environment 的出网声明当隔离用——沿用 [managed-agents-comparison.md](managed-agents-comparison.md)
     §6 第 4 条的结论。

---

## 参考

- 交互式创建：`api/services/agent/composer_service.py`、`api/services/agent/composer_validator.py`、
  `api/clients/agent_backend/request_builder.py`、`api/models/agent_config_entities.py`
- 追踪：`dify-agent/src/dify_agent/runtime/observability.py`、
  `dify-agent/src/dify_agent/runtime/application_trace_exporter.py`、
  `dify-agent/src/dify_agent/protocol/tracing.py`、`api/services/tracing/service.py`、
  `api/repositories/application_trace_repository.py`、`api/models/application_trace.py`、
  `api/core/ops/unified_trace/`
- 评测零件：`api/core/workflow/nodes/agent_v2/output_failure_orchestrator.py`、
  `api/core/workflow/nodes/agent_v2/output_type_checker.py`、`web/features/new-rag/quality/`
- 边界：`dify-agent/src/dify_agent/runtime/runner.py`、`dify-agent/src/dify_agent/runtime/modules.py`、
  `api/staffos/managed/budget.py`、`api/staffos/managed/events.py`
- 本目录：[managed-agents-comparison.md](managed-agents-comparison.md)、
  [sandbox-gateway-design.md](sandbox-gateway-design.md)、[invocation-log.md](invocation-log.md)、
  [ops-overview.md](ops-overview.md)、[audit-log.md](audit-log.md)
