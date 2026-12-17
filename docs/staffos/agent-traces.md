# 本地执行轨迹（Agent 与应用）

Agent 出了问题要排查，得看清它这一次到底做了什么：调了几次模型、每次多少 Token、调了哪些工具、
哪一步报错、时间花在哪儿。上游 1.18 已经能把这棵树采下来——agent 后端的每次模型请求、工具调用
都是一个 span，经内部接口进 `application_trace_*` 收件箱，组装成一棵 `CanonicalTrace`——
但它只做一件事：**发给外部追踪服务**（Langfuse、LangSmith、Phoenix……）。没配外部服务的应用，
运行开始时就冻结成 `not_collected`，agent 后端一个 span 都不报；配了的，树发出去以后收件箱
7 天就清。离线部署、或者客户不允许把对话发到第三方的场景，等于没有轨迹。

本功能把这棵树**留在本库**，在控制台里直接看：

- 没配外部服务的应用也照常采集；配了的照常导出，同时本地留一份。
- 没配外部服务的应用，工作流 / 对话流的**每次运行**都采集，不只是含 Agent 节点的：每个节点、
  LLM 节点发出的消息、迭代与循环、Agent 节点里的每次模型请求与工具调用，在一棵树里（见「应用的运行」）。
- 聊天、Agent 聊天（旧版 Agent）、文本生成应用的**每条消息**也采集：模型实际收到的提示词（系统提示词、
  检索到的上下文、历史、问题）、回答、Token、耗时；Agent 聊天按轮拆成模型请求与工具调用（见「聊天类应用的消息」）。
- 每棵树写一行 `staffos_agent_traces`，写入时就算好模型请求数、工具调用数、工具出错数、Token、费用。
- 上游显示「外部追踪」那一行的每个地方都多一行「执行轨迹」——应用日志里的运行详情、编辑器的试运行
  与运行历史、追踪页里的 Agent 节点、节点的上次运行、智能体日志；聊天类消息的「提示词日志」「Agent 日志」
  顶部也有这一行；调用日志每行多一个「轨迹」按钮。
  点开是查看器：瀑布图、规则诊断、步骤详情、内容窗口。
- 默认**不存内容**（提示词、回答、工具参数），排查时按应用临时打开「内容窗口」。
- 轨迹与内容各有保留期，到期由 retention 队列清理。

设计背景与后续分期（评测、执行边界）见 [agent-evals-tracing-boundaries.md](agent-evals-tracing-boundaries.md)。

## 开关

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAFFOS_AGENT_TRACE_ENABLED` | 跟随 `ENTERPRISE_MODE` | 总开关。关闭时：不额外采集、不留本地副本、接口一律 404 `agent_trace_disabled`、前端不渲染 |
| `OPS_AGENT_TRACE_ENABLED`（上游） | `false` | api/worker 侧的应用级 Agent 追踪。**必须为 `true`**，否则根本没有树可留。启动时 staffos 扩展层若发现它关着会打一条 warning |
| `DIFY_AGENT_APPLICATION_TRACING_ENABLED`（上游） | `false` | agent_backend 侧的上报。**必须为 `true`**。agent_backend 只读 `docker/.env`，所以要写在那里 |
| `STAFFOS_AGENT_TRACE_CAPTURE_CONTENT` | `false` | `true`＝所有运行都存内容，内容窗口就不再需要 |
| `STAFFOS_AGENT_TRACE_RETENTION_DAYS` | `180` | 轨迹保留天数，`0`＝永久 |
| `STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS` | `30` | 内容保留天数，`0`＝永久。到期只清内容，步骤与耗时留到轨迹到期 |

`docker/.env.staffos` 里这几项已经写好（两个上游开关为 `true`）。

> 打开 `OPS_AGENT_TRACE_ENABLED` 本身也改变**配了外部服务的应用**：上游不再为每条 trace 建旧的
> provider 实例逐条发送，改走应用级追踪通道——运行开始时冻结目的地、经持久收件箱组装整棵树
> （含 Agent 内部的 span）再导出。这是上游的行为，不是本功能加的；发不发内容仍由该应用自己的追踪
> 设置决定。

## 怎么接进上游的

上游的采集链路一个字不改，只在七个决定点各挂一个过滤 hook（`api/staffos/traces/collection.py`，
注入点台账 190–192、195–197、199）：

| hook | 位置 | 做什么 |
|---|---|---|
| `application_trace.workflow_collected` | `runtime_bridge.freeze_workflow_run`，工作流 / 对话流运行开始时 | 上游只冻结含 Agent v2 节点的图。没有外部目的地的应用：每次运行都冻结。有外部目的地的应用照上游的规则，不含 Agent 的运行仍走旧导出 |
| `application_trace.queue_enabled` | `runtime_bridge.queue_enabled_at_start` | 上游只给开了追踪设置的应用把运行终态排进 `ops_trace` 队列。没开的工作流 / 对话流应用也排，轨迹在运行结束后几秒内就绪，不用等对账；聊天、Agent 聊天、文本生成应用也排——它们的消息要等终态到了才采 |
| `application_trace.message_terminal` | `runtime_bridge.capture_terminal`，worker 交付终态时 | 聊天、Agent 聊天、文本生成应用的消息终态：没有外部目的地的应用在这里接走，冻结、建树、交付（`messages.py`）。其余终态原样交给上游 |
| `application_trace.run_frozen` | `ApplicationTraceRepository.start`，冻结策略时 | 没有外部目的地的应用：`not_collected` 改成 `collecting`，打开 Agent span，内容按开关或内容窗口决定。有外部目的地的应用原样不动 |
| `application_trace.span_ingested` | `ApplicationTraceRepository.ingest`，上游清洗完每个 span 的属性之后 | 只在本地采、且保留内容的运行：系统提示词（`gen_ai.system_instructions`）不按上游的 16,000 字符截断。配了外部服务的运行原样不动——批次就是导出的内容 |
| `application_trace.assembled` | `ApplicationTracingService.deliver`，组装完之后 | 把树写进 `staffos_agent_traces`。只在本地采的运行到此为止、记 `accepted`——没有别处可发，交给上游导出到 provider `""` 会被记成 `provider_export_rejected` |
| `application_trace.status_run` | `ApplicationTracingService._status_for_run` | 上游日志面板的「外部追踪」行读这个状态；只在本地采的运行在这里报 `not_collected`，免得显示「正在发送至 」后面空着 |

「只在本地采」靠冻结记录本身识别：`provider == ""` 且 `capture_agent is True`。上游自己从不写出
这一对（不导出的运行 `capture_agent` 必为假，启动失败时写的那条也是），所以不用加列，也不会跟
冻结时的决定对不上。

这些 hook 在扩展层显式注册（`collection.register()`），不靠 import 时的装饰器：它们在上游的采集
路径上，只是 import 了这个模块的测试进程不能让上游自己的 tracing 测试也走过它们。注册与开关无关，
只有决定「采不采、多快交」的四个（`workflow_collected`、`queue_enabled`、`message_terminal`、`run_frozen`）读开关——开关
关闭前已经冻结成「只在本地采」的运行，仍要由其余几个 hook 收尾和隐藏。

### 应用的运行

上游只把含 Agent v2 节点的工作流交给这条采集链路，其余运行留在旧的导出路径上——那条路只为配了
外部服务的应用服务。没配外部服务的应用没有旧导出可保留，所以它的工作流 / 对话流运行一律冻结采集
（台账 196），运行结束时终态直接排队（台账 197）。

树不是我们拼的：终态由上游自己的 `CanonicalTraceBuilder` 从节点执行记录组装，和它发给外部服务的
那棵一样——

- 根：对话流是那条消息（查看器里叫「对话流消息」），下面是工作流运行（「工作流运行」）；工作流
  直接以运行为根。
- 每个节点一个 span，按节点标题显示；迭代、循环的每一轮各有一个包装 span，轮里的节点挂在下面。
- LLM 节点是「模型」类型：输入是上游给它存的消息（`{role, text, files}`，即这个节点发出的、含系统
  提示词），输出、Token 照存；知识检索是「检索」，工具节点是「工具」。
- Agent 节点下面挂着这个 Agent 自己的每次模型请求和工具调用（与智能体日志里看到的同一套）。

代价与上游给开了追踪的应用付的一样：每次运行开始时冻结一次（对应用行加一次短锁），结束时一个
`ops_trace` 任务，组装后本地一行。配了外部服务的应用这一块不变。

### 聊天类应用的消息

聊天、Agent 聊天（旧版 Agent）、文本生成这三类应用，上游一条消息都不采：没有任何地方为它们冻结运行，
终态只交给旧导出。它们也没有 agent 后端上报 span，能看的全在库里，所以本地在终态
到 worker 时一次做完（`api/staffos/traces/messages.py`）：

- 冻结：此时才经上游自己的 `start()` 冻结，得到的是和别处一样的「只在本地采」的运行（台账 190）。
  树在冻结**之前**建好——建不出来就不留一条永远等不到终态的运行。
- 树：根是这条消息（查看器里叫「消息」），输入是用户的问题和变量，输出是回答。
  - 聊天、文本生成：下面一次模型请求，放在消息的最后 `provider_response_latency` 秒——前面那段是检索、
    审核等。输入是上游给这次请求存的提示词（`Message.message`，`{role, text, files}`）：系统提示词、
    检索到的上下文、历史、问题，就是模型收到的那一份。
  - Agent 聊天：按 `MessageAgentThought` 逐轮——每轮一次模型请求（这一轮自己的 Token、说了什么、要调的工具），
    后面依次是这一轮调的工具（输入、输出、出错、耗时）。库里只存了**最后一轮**的提示词，所以只有最后
    那次模型请求带输入，前几轮不编。
- 交付：`terminal` + `schedule`，之后与 Agent 运行一样由 `deliver` 组装、写进本地表。

上游对 Agent 应用的消息会丢掉合成的模型 span（它的模型请求由 agent 后端上报）；这三类没有别的来源，
所以按工作流的方式重映射，模型请求留着。

消息的运行要等终态到 worker 才建立，比回答晚几秒（`ops_trace` 队列的批间隔加任务本身）。这段时间里
查的人看到的是「整理中」：没有运行、但应用会采、消息在 `OPS_AGENT_TRACE_COLLECTION_TIMEOUT`（默认 180 秒）
内变过的，接口报 `collecting`（`messages.on_its_way`），前端照常每 3 秒重问；更早的消息报 `not_collected`。

**写失败不影响运行。** 轨迹在运行结束后由 worker 异步组装，写本地表发生在那时，运行早已返回。
写失败时：只在本地采的运行抛 `RetryableTraceDispatchError`，走上游自己的退避重试（最多
`OPS_AGENT_TRACE_MAX_ATTEMPTS` 次）；配了外部服务的运行只记 warning，照常导出。

## 存什么

一棵树一行，主键就是上游的 `application_trace_runs.id`。同一次运行重试导出会重新组装，`keep`
按主键覆盖，不会变成两行。

| 列 | 说明 |
|---|---|
| `source_kind` / `source_id` | 上游的来源：`message`（对话类）或 `workflow`（工作流运行，节点执行挂在它的树里）|
| `status` / `error` | 根 span 的结果 |
| `started_at` / `ended_at` / `duration_ms` | 全树最早开始到最晚结束 |
| `llm_calls`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`total_price`、`currency` | **只数 LLM span**。上游归一化已经把 Agent/链路 span 上报的汇总用量挪进 `aggregate_*`，全部 span 相加会重复计数 |
| `tool_calls` / `tool_errors` | TOOL span 数与其中出错的数。没存内容时错误信息是上游的通用文案，但哪一步出错仍然知道 |
| `content_captured` | 这次运行是否保留了内容 |
| `spans` | 整棵树一份 JSON（id、父 id、名称、类型、状态、错误、起止时间、metadata、输入、输出）。轨迹只会整棵读，拆成一 span 一行只会让读取变成一次大扫描 |

## 查看器

`web/staffos/agent-trace/`：

- **概要**：结果、耗时、模型请求数、工具调用数（含出错数）、Token（输入 / 输出）、费用。
- **值得先看**：规则诊断，按最可能的原因排序——运行失败、工具出错、同一工具在一次运行里被调用
  ≥3 次（多半在打转）、模型请求 ≥10 次（可能绕了远路）、某个模型请求或工具调用耗时 ≥10 秒且占全程
  一半以上、某一步没有结束。点一条跳到对应步骤。这是提示不是结论：同一工具调三次也可能是正常的批量。
  「打转」「绕远路」两条只数 Agent 自己做的选择：工作流自己的 LLM 节点、工具节点按图来跑，迭代 50 项
  就是 50 次，不算。
- **瀑布图**：按树的深度优先顺序、同级按开始时间排，所有步骤共用一条时间轴。默认选中节点执行
  自己的 span（从工作流节点进来时）或第一个出错的步骤。
- **步骤详情**：类型、结果、开始于、耗时、模型、Token、费用、错误；保留了内容时显示输入与输出；
  其余 metadata 折叠在「属性」里。模型请求的输入输出按消息分块显示（见下节「模型请求的输入」），
  另有「原始 JSON」可逐字核对，发给模型的工具定义单独折叠在「工具定义」里。
- **内容窗口**：见下节。

### 模型请求的输入

保留了内容时，模型请求的「输入」就是**实际发给模型的消息**，按 agent 后端模型适配器
（`dify-agent/src/dify_agent/adapters/llm/model.py`）的规则还原（`api/staffos/traces/prompt.py`）：

- 最前面一条系统消息：历史里所有系统消息的文本，再接上 agent 后端组装的系统提示词（内置的 shell
  工具说明、技能、Agent 自己写的提示词……），用空行连起来——适配器 `_order_system_messages_first`
  就是这样合成一条的。上游的归一化不把 `gen_ai.system_instructions` 放进输入，所以这一条是
  写入时从这次运行的 span 批次里读回来补上的。
- 之后按原顺序是对话历史：用户消息、助手消息（含思考过程——适配器会用 `<think>` 包起来发回给
  模型）、工具调用，以及每条工具结果各自一条 `tool` 消息（OpenTelemetry 把工具结果记在 `user`
  消息里，适配器实际发的是 `ToolPromptMessage`）。

查看器里系统提示词默认折叠，标题上带字符数；它在一次运行的每个模型请求里通常一样，折起来
对话本身才显眼。适配器若改了这两条规则，`prompt.py` 要跟着改。

工作流的 LLM 节点不走这套还原：上游给它存的 `{role, text, files}` 本来就是它发出的消息，系统提示词
在里面，原样显示（`prompt.as_sent` 遇到不是 `{role, parts}` 的消息就不动）。

截断：上游接收时把每个字符串截到 16,000 字符并标 `[truncated]`。系统提示词是一整段，单内置的
shell 说明就约 1 万字符，Agent 自己的提示词在最后，截断丢的恰好是它——所以只在本地采的运行
接收时保留整段（受上游单批 2 MB 上限约束）。其余内容（用户消息、工具结果等）仍按 16,000 截断；
配了外部服务的运行，系统提示词也按上游截断。

### 入口

「执行轨迹」一行挂在上游的「外部追踪」行组件 `ExternalTraceRow` 上（台账 198）：上游在哪儿显示
一次运行的追踪状态，这一行就跟到哪儿，一处包住全部入口。

| 入口 | 位置 | 接口 |
|---|---|---|
| 应用的运行详情 | 应用日志里工作流 / 对话流运行的「结果」页，编辑器的试运行与运行历史 | `GET /console/api/staffos/apps/<app_id>/traces/workflow/<workflow_run_id>` |
| 追踪页里的 Agent 节点 | 每个 Agent v2 节点下一行，数的是这个节点里的模型请求与工具调用；点开定位到这个节点 | 同上——一个运行面板里各行共用一个请求，节点在树里找 |
| 节点的上次运行 | 编辑器里 Agent 节点的「上次运行」（单步运行） | `.../apps/<app_id>/traces/node/<node_execution_id>` |
| 智能体日志 | 每条消息下 | 直接对话：`GET /console/api/staffos/agent/<agent_id>/traces/<message_id>`；来自工作流的消息按该工作流应用里的 Agent 节点执行查：`.../apps/<app_id>/traces/node/<node_execution_id>` |
| 调用日志 | 每行末尾「查看」按钮（托管智能体的轮次没有）；点了才请求，不为一页 20 行发 20 个请求 | `GET /console/api/staffos/apps/<app_id>/traces/<message\|workflow>/<id>` |
| 聊天类消息的日志 | 聊天、文本生成消息的「提示词日志」、Agent 聊天消息的「Agent 日志」顶部（台账 200、201）——应用日志里每条回答的「日志」按钮（台账 202，上游只给对话流开了这个按钮），以及编排页调试预览里的同一个按钮 | `.../apps/<app_id>/traces/message/<message_id>` |

追踪页里只有 Agent 节点带这一行，是上游「外部追踪」行本来的位置；看别的节点，从运行那一行打开、
在瀑布图里点它。

「执行轨迹」一行在这些情况下不渲染，面板与上游完全一样：上游构建（前端 `ENTERPRISE_MODE`
关）、开关关闭（404 `agent_trace_disabled`）、没权限（403）、这次运行什么都没采到（`not_collected`，
比如配了外部服务的应用里的聊天消息、或者发生在开启之前）。还在采集时显示「整理中…」并每 3 秒重问一次。

接口返回四种状态：`ready`（树在）、`collecting`（运行未完或最后一批 span 在路上）、`not_collected`、
`unavailable`（采集开始了但没有完成，`reason` 是上游的错误码，比如 `agent_trace_collection_incomplete`；
或者 `not_kept`：开启本地留存之前就已导出、或者已过保留期被清掉）。

## 权限

与上游「外部追踪」状态接口同一套准入：

| 操作 | 智能体入口 | 应用入口 |
|---|---|---|
| 看轨迹 | `AGENT_LOG_MANAGE` | `APP_LOG_AND_ANNOTATION`；应用是智能体的时另加 `AGENT_LOG_MANAGE` |
| 看内容窗口状态 | `AGENT_MONITOR` | `APP_MONITOR`；智能体的另加 `AGENT_MONITOR` |
| 打开 / 关闭内容窗口 | 所有者 / 管理员 / 编辑者，且 `AGENT_EDIT` | 所有者 / 管理员 / 编辑者，且 `APP_TRACING_CONFIG`；智能体的另加 `AGENT_EDIT` |

不存内容时，轨迹里没有日志页上看不到的东西；存内容等同于改应用的追踪设置，所以要求同一档权限。
应用入口上那条「智能体的另加」不是多余的：上游的 `PlainApp` 遇到智能体背后的应用会让开，不做任何
资源级判定（上游 trace-runs 状态接口就是这样，它只返回状态，无所谓）；这里可能带内容，所以照
`controllers/console/app/app.py` 的写法配上 `AgentBehindApp`。调用日志页本身只给工作空间管理员。

## 内容窗口

内容默认不存：一个部署里装的是别人的对话，这是对的默认值；但正在排查某个应用的那一小时，这又是错的。
所以按应用临时打开，到时自己关上（`api/staffos/traces/content_window.py`）：

- Redis 一个带 TTL 的键 `staffos:agent-trace:content-window:<tenant>:<app>`，没有表，没有「忘了关」。
- 时长 1–24 小时，查看器里给 1 / 4 / 24 小时三个按钮，可以提前关闭。
- 打开和关闭是控制台写操作，审计日志记下谁、什么时候。
- 决定随运行一起冻结：窗口开着时**开始**的运行保留内容，窗口在一次长运行中途关上，也不会留下半截内容。
- 只对没有外部服务的应用有意义。配了外部服务的应用以它自己的 `capture_content` 为准——在这里打开
  就等于也把内容发给那个服务，所以查看器在这种应用上不给按钮，只说明一句。
- Redis 读不出来时按「没开」处理：这次运行照常采集，只是不留内容。

## 保留期

每天 04:50 由 `retention` 队列跑 `purge_agent_traces_task`（与审计日志的 04:30 错开），按 500 行一批：

1. 删掉 `created_at` 早于 `STAFFOS_AGENT_TRACE_RETENTION_DAYS` 的轨迹；
2. 把早于 `STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS` 且还带内容的轨迹清掉输入、输出与错误原文
   （错误换成上游没存内容时用的同一句通用文案），标记为不含内容。

上游自己的收件箱（`application_trace_*`）仍按 `OPS_AGENT_TRACE_RETENTION_DAYS`（默认 7 天）清理，
与这里无关。

## 已知限制

- **worker 必须消费 `ops_trace` 队列。** 只在本地采的工作流运行，终态排进这个队列由
  `process_trace_tasks` 交付（台账 197）；排队丢了的，由上游的对账任务（`reconcile_application_traces`，
  `ENABLE_APPLICATION_TRACE_RECONCILE_TASK`，每 30 秒一轮）从已提交的运行记录里补回，所以 beat 也要在
  （`OPS_AGENT_TRACE_ENABLED` 打开时上游自动排进 beat）。
- **聊天类消息的知识检索不单列一步。** 检索的耗时库里没有记录，检索到的内容已经在模型请求的提示词里；
  消息开始到模型请求开始之间那段就是检索、审核等。
- **Agent 聊天只有最后一轮带提示词。** 上游只存最后一次请求的消息，前几轮的输入不编造。
- **配了外部服务的应用，聊天类消息不在本地留。** 和下面不含 Agent 的工作流运行一个道理。
- **配了外部服务的应用，不含 Agent 的工作流运行不在本地留。** 它们走上游旧的逐条导出，不经过这条
  采集链路；改它等于改这些应用发给外部服务的方式，这里不做。
- **托管智能体（Managed Agents）的会话不在这里。** 它们在 agent 后端执行，有自己的事件账本，
  在「托管智能体 → 会话」里看；并进同一个查看器是后续的事（设计稿 §3.3）。
- **没有「抽样存内容」这一档。** 设计稿 §3.4 的三档里做了「关」和「全存」，加上按应用的限时窗口；
  按比例抽样留待需要时再做。
- **配了外部服务的应用，内容随那个服务的设置走。** 那边不存内容，本地这份也不存。
- **运行中途崩溃的，没有本地树。** 采集要等所有 invocation 收尾才组装；agent 后端在运行中途挂掉，
  上游会在超时后把运行记成 `agent_trace_collection_incomplete`，查看器显示为 `unavailable`。
- **超过 `OPS_AGENT_TRACE_MAX_SPANS`（默认 4096）的树上游就不收了**，同样是 `unavailable`。
- **开启之前的运行没有轨迹。** 冻结发生在运行开始时（聊天类消息在终态到达时），开关打开之后开始的运行、
  之后结束的消息才会被采集。

## 代码位置

| 位置 | 内容 |
|---|---|
| `api/staffos/traces/collection.py` | 七个 hook 与注册 |
| `api/staffos/traces/messages.py` | 聊天、Agent 聊天、文本生成消息的冻结、建树与交付；终态未到时报「整理中」 |
| `api/staffos/traces/prompt.py` | 系统提示词的规整，与「实际发给模型的消息」的还原规则 |
| `api/staffos/traces/store.py` | 写入（含汇总）、读取、保留期清理 |
| `api/staffos/traces/lookup.py` | 来源 → 轨迹的四种状态、序列化、内容窗口状态 |
| `api/staffos/traces/content_window.py` | 内容窗口 |
| `api/staffos/traces/models.py`、`api/migrations/versions/2026_11_07_1200-e8c3a7f15b20_staffos_agent_traces.py` | 表 |
| `api/staffos/traces/tasks.py` | 清理任务 |
| `api/controllers/staffos/agent_traces_api.py` | 控制台接口 |
| `api/extensions/ext_staffos.py` 的 `_register_agent_traces` | 注册 hook 与清理定时 |
| `web/staffos/agent-trace/` | 客户端、布局与诊断规则、查看器、「执行轨迹」一行与按钮（挂在上游 `ExternalTraceRow` 上，台账 198；聊天类消息的日志弹窗，台账 200–202） |
| `api/tests/unit_tests/staffos/traces/`、`web/staffos/__tests__/agent-trace.spec.tsx` | 测试 |
