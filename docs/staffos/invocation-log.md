# 调用日志与可观测数据外送

上游的运行记录只能逐个应用看：进某个应用的「日志」页，才看得到它的对话或工作流运行。要回答
「今天全平台失败了多少次」「这个人这周都调用了哪些应用」「定时触发的那批工作流是不是都跑完了」，
得一个应用一个应用地翻。上游也有完整的 OpenTelemetry 导出器，能把运行、节点、Token、耗时推到
客户自己的观测平台，但只在 Enterprise 版里打开。

本功能补这两块：

- **调用日志**：控制台「调用日志」页，把工作空间里所有应用的每一次运行放进一张表，带来源、状态、
  耗时、Token 和操作人，可筛选、可导出。只读上游已有的表，不额外落一份运行记录。
- **可观测数据外送**：在不改上游文件的前提下打开上游的企业遥测导出器，把 trace 和指标按 OTLP
  推到客户的采集器，事件日志写进容器标准输出，由客户的日志采集收走。

## 调用日志

### 收什么

上游把一次运行记在三处之一，取决于是什么在运行：

| 运行 | 来源表 | 说明 |
|---|---|---|
| 对话类应用的每一轮（聊天、文本生成、Agent、高级编排对话） | `messages` | 高级编排对话的一轮同时有一条工作流运行；**以消息为准只列一次**，状态、耗时、Token 取自那条运行 |
| 工作流应用的每一次运行 | `workflow_runs`（`type = 'workflow'`） | 知识流水线、片段不是给人调用的应用，不列 |
| 托管智能体（Managed Agents）的每一轮 | `staffos_managed_session_turns` | 在智能体后端执行，上游两张表里都没有；没有 Token，耗时取到最后一次状态更新为止 |

三者用 `UNION ALL` 拼成同一组列，筛选、排序、分页都在数据库里做。

### 来源与状态

来源和状态归一成同一套词，页面不必知道一行来自哪张表：

| 来源 | 消息（`invoke_from`） | 工作流运行 |
|---|---|---|
| 发布页 | `web-app` | 应用日志的 `created_from = web-app` |
| API | `service-api`、`openapi`；更早的消息没有 `invoke_from` 且不是控制台发起的 | `triggered_from = app-run` 且不是发布页、探索 |
| 探索 | `explore` | `created_from = installed-app` |
| 调试 | `debugger`；更早的、控制台发起的消息 | `triggered_from = debugging` |
| 触发器 | `trigger` | `triggered_from` 为 `schedule` / `webhook` / `plugin` |
| 托管 | — | —（托管智能体的每一轮都是这一项） |
| 其他 | 其余取值 | 其余取值 |

| 状态 | 含义 |
|---|---|
| 成功 | 运行 `succeeded` / `partial-succeeded`；没有运行的消息 `normal`；托管轮次 `done` |
| 失败 | 运行 `failed`；消息 `error`；托管轮次 `failed` |
| 已停止 | 运行 `stopped`（用户手动停止） |
| 运行中 | 其余：运行中、排队、暂停等待人工输入；托管轮次 `queued` / `claimed` |

错误信息只取前 300 个字，完整内容在应用自己的日志页（应用名可点进去）。

### 操作人

| 运行是谁发起的 | 显示 |
|---|---|
| 控制台账号（调试、控制台里的预览） | 姓名与邮箱 |
| 发布页访客，且经过了发布页把关 | **门户用户**：姓名与门户账号编号 |
| 发布页访客，未经把关（应用设为「任何人」、或没开StaffOS Platform） | 「终端用户」，附上游的会话标识（`browser:…`） |
| API 调用 | 「终端用户」，附调用方传入的 `user`（`service-api:…`） |
| 托管智能体 | 会话标题 |

上游的发布页访客是匿名的 `EndUser`：每个浏览器每个应用一条，只有一个会话 id。打开
[发布页访问控制](webapp-access-control.md)后，每个请求本来就要核验门户会话，把关通过时顺手记下
「这张 passport 背后是哪个门户用户」（表 `staffos_end_user_identities`，每个 `EndUser` 一行，记最后
一次看到的人）。调用日志按这张表把匿名访客换成人名。同一个人一小时内只写一次库（Redis 记着），
换了人或第一次出现才再写；Redis 不可用时每次都写，只是慢一点。写失败不影响访客进入。

这张表从开关打开那一刻开始记，**不回填**：开关打开之前的发布页运行仍显示为终端用户，直到那位访客
再次用同一个浏览器打开这个应用。

### 谁能看

工作空间所有者与管理员。页面与接口各判一次，普通成员只看到「仅对管理员开放」。看到的是本工作空间
**所有**应用的运行，包括自己平时没有权限进入的应用——这是这张表存在的意义，也是只给管理员的原因。

### 页面

控制台左侧导航「接入」分组下的「调用日志」（`/invocations`），排在「审计日志」之后，只在
`ENTERPRISE_MODE` 构建里出现、只给管理员显示。

- 筛选：关键字（匹配应用名、控制台姓名/邮箱、门户姓名，或精确匹配门户账号编号）、来源、状态、
  起止日期（按浏览器时区的整天，含结束当天）。点「查询」才生效。
- **不选日期时只看最近 30 天**，页脚会写明。运行记录涨得比审计记录快得多，「从平台上线至今」不该是
  默认查询。
- 应用名链接到上游该应用的「日志」页，在那里看输入、输出和节点明细。托管智能体的轮次在上游没有
  日志页，不加链接。
- 导出：按当前筛选导出 CSV，最多 50,000 行，带 BOM，Excel 直接打开中文不乱码。

### 接口

挂在企业控制台蓝图上（`/console/api/staffos/...`），都只接受管理员：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/invocations?page=&limit=&keyword=&app_id=&source=&status=&since=&until=` | 分页列表，`limit` 最大 100；`since`/`until` 为 ISO 8601 时刻，`until` 不含；两者都不给时取最近 30 天 |
| GET | `/invocations/export?...` | 同样的筛选，流式 CSV |

开关关闭时两者都回 404 `invocation_log_disabled`；筛选参数不合法回 400 `invalid_filters`。

### 开关

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAFFOS_INVOCATION_LOG_ENABLED` | 留空＝跟随 `ENTERPRISE_MODE` | 关闭时页面显示「当前部署未开启调用日志」，发布页把关也不再记门户用户 |

门户用户的记录还要求StaffOS Platform与发布页访问控制都打开（`STAFFOS_PLATFORM_ENABLED`、
`STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED`）；没开时调用日志照常可用，只是发布页访客都显示为终端用户。

## 可观测数据外送

### 送什么

上游 `api/enterprise/telemetry` 是一套完整的 OpenTelemetry 导出器：

- **trace**（OTLP）：每次工作流运行（含高级编排对话的每一轮）一条，每个节点一个 span。
- **指标**（OTLP）：请求数、Token（按输入/输出、模型细分）、错误数等计数器与耗时直方图，按租户、
  应用打标签。
- **事件日志**（**不走 OTLP**）：每个 span 一条伴随日志，对话消息、工具调用、知识检索、内容审核、
  应用增删改、用户反馈等另有独立日志，都带 trace id。它们写进 api / worker 容器的标准输出（logger
  `dify.telemetry`）；设 `LOG_OUTPUT_FORMAT=json` 后是一行一个 JSON，由客户已有的日志采集
  （Loki、Elastic 等）收走，按 trace id 和 trace 对上。

字段定义见上游 `api/enterprise/telemetry/DATA_DICTIONARY.md`。**输入、输出、提示词默认不送**
（`ENTERPRISE_INCLUDE_CONTENT=false`，上游的默认值），只送元数据。

### 怎么开

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAFFOS_TELEMETRY_EXPORT_ENABLED` | 留空＝跟随 `ENTERPRISE_MODE` | 本项目的开关 |
| `ENTERPRISE_OTLP_ENDPOINT` | 空 | 采集器的基地址，例如 `http://otel-collector:4318`；走 http 时会自动拼上 `/v1/traces`、`/v1/metrics`，不要自己带。**为空时什么都不送**，即使上面的开关是开的 |
| `ENTERPRISE_OTLP_PROTOCOL` | `http` | `http` 或 `grpc` |
| `ENTERPRISE_OTLP_HEADERS` | 空 | 附加请求头，`key=value,key2=value2` |
| `ENTERPRISE_OTLP_API_KEY` | 空 | 作为 Bearer 令牌发送 |
| `ENTERPRISE_INCLUDE_CONTENT` | `false` | 是否连同输入输出一起送。打开前先确认采集端的数据可以存放这些内容 |
| `ENTERPRISE_OTEL_SAMPLING_RATE` | `1.0` | trace 采样率，0–1 |

后五项是上游变量，名字照搬，写进 `.env` 即可传进容器（compose 的 `env_file` 包含 `.env`）。改完重启
`api`、`worker`、`worker_beat`。api 启动日志里出现 `staffos telemetry export enabled: <地址> over <协议>`
即为已生效；开关开着但地址为空时会打一行 `ENTERPRISE_OTLP_ENDPOINT is empty: nothing is sent`。

### 实现

上游只用一个判断把它锁在 Enterprise 版里：`DEPLOYMENT_EDITION == ENTERPRISE and
ENTERPRISE_TELEMETRY_ENABLED`，分别在三处被问到。直接把版本改成 Enterprise 不可行——许可证校验和
十几条 Enterprise 专属路径都跟着这个值走。所以 `api/staffos/telemetry_export.py` 在启动时从外面
解开这一个判断，**不改上游文件**：

- 替换运行时询问的两个判断函数：`enterprise.telemetry.exporter.is_enterprise_telemetry_enabled`
  （经 `core.telemetry.gateway` 调用）与 `extensions.ext_enterprise_telemetry.is_enabled`
  （`tasks/ops_trace_task.py` 调用）。所有调用方都在调用时才 import，拿到的就是替换后的函数。
- 建好 `ext_enterprise_telemetry` 本该在启动时建的导出器，连同事件处理器与退出时的 flush——那个扩展
  先于本扩展运行，当时判断不通过就跳过了。
- 把指标与日志任务 `process_enterprise_telemetry` 登记进 Celery，并改投 `ops_trace` 队列。上游给它
  单独开了 `enterprise_telemetry` 队列，而本部署的 worker 不消费这个队列，事件会一直堆在 Redis 里。
  `ops_trace` 在 worker 的默认队列里，上游的 trace 任务本来就走它。

上游若改了版本判断的位置或函数名，这里会静默失效（什么都不送，不报错）。依赖的符号登记在
[injection-points.md](injection-points.md) 的「上游依赖」表，`scripts/staffos_verify.py` 在合并时检查。

## 已知限制

- **共用浏览器**：门户用户按 `EndUser` 记最后一次看到的人。两个人轮流用同一个浏览器打开同一个应用，
  换人之前的运行会显示为后一个人。
- **门户用户不回填**：见「操作人」一节。
- **托管智能体的轮次没有 Token**，耗时算到该轮最后一次状态更新，比实际执行时间略长。Token 和计费在
  托管智能体的会话详情里。
- **大范围查询会慢**：列表按工作空间扫描三张表再排序。默认 30 天的窗口在本部署的量级下没有问题；
  一次选上一整年、又不加别的条件时，要等一会儿。导出同理，上限 50,000 行。
- **遥测只覆盖上游已埋点的地方**：托管智能体的轮次在智能体后端执行，不经过上游的 trace 管线，
  外送数据里没有它们。
- 云端域名的控制台前端（`agentstudio-web-cloud`）要随本次一起重新部署才有这个页面。

## 代码位置

| 位置 | 内容 |
|---|---|
| `api/staffos/invocations/query.py` | 三张表的合并、来源与状态归一、操作人、筛选、分页、CSV 导出 |
| `api/staffos/invocations/portal_users.py` | 发布页把关时记下门户用户 |
| `api/staffos/invocations/models.py` | 表 `staffos_end_user_identities`（迁移 `d7b3f1a9c264`） |
| `api/staffos/portal_access/webapp.py` | 把关通过后调用 `portal_users.remember` |
| `api/controllers/staffos/invocations_api.py` | 控制台接口 |
| `api/staffos/telemetry_export.py` | 解开上游遥测的版本判断，任务改投 `ops_trace` |
| `api/extensions/ext_staffos.py` | `_register_telemetry_export` |
| `web/staffos/invocations/` | 页面、接口客户端、导航可见性 |
| `web/app/(commonLayout)/invocations/page.tsx` | 路由（台账 182） |
| `api/tests/unit_tests/staffos/invocations/`、`web/staffos/__tests__/invocation-log.spec.tsx` | 测试 |
