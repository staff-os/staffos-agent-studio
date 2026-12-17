# 注入点台账

本文件是企业定制对**上游文件**所做改动的唯一清单，也是每次合并上游后的检查依据。

## 规则

1. **台账之外不允许存在任何对上游文件的改动。** 新增改动必须先登记本表。
2. 优先选择**追加型**改动（在清单、注册表、函数末尾追加），避免修改上游已有逻辑。
3. 所有改动在代码中以 `[staffos]` 标记，便于 `grep -rn "\[staffos\]"` 全量定位。
4. 台账长度是本 fork 的健康度指标。原定目标是 8 条以内，实际停不住——
   条目 20–34 是一次外链裁剪带来的 15 条，全部同型（把一个入口包进开关）。
   增长几乎只来自这一类，所以新增之前先问：**上游有没有现成的组件可以只包一次？**
   条目 21、31 和 40 就是这么来的，各自一处守卫盖住了一批入口。

## 当前注入点

编号按登记先后分配，表格按**文件**分组——合并冲突是按文件来的，同一文件的注入点放在一起才好核对。

| # | 文件 | 锚点 | 类型 | 目的 | 合并后验证 |
|---|------|------|------|------|-----------|
| 1 | `api/configs/app_config.py` | import 区 | 追加 | 引入企业配置类 | 该 import 仍存在 |
| 2 | `api/configs/app_config.py` | `DifyConfig` 基类列表末尾 | 追加 | 混入企业配置 | 八个配置类仍在基类列表中（最新一个是 `StaffOSAgentQualityConfig`），且 `StaffOSEnterpriseModeConfig` 排在其余七个之前——总开关要先解析出来，其余几个的 validator 才能读到它。`StaffOSDataScopingConfig` 是其中唯一不读总开关的（普通 `bool`、默认 `False`），它的位置无所谓，别顺手给它加上 `ModeFollowingBool` |
| 3 | `api/services/system_feature_service.py` | `_fulfill_system_params_from_env` 末尾 | 追加 | 调用 branding 注入 | 调用行仍在该方法内，且该方法仍在 ENTERPRISE 分支**之前**被调用 |
| 4 | `api/services/system_feature_service.py` | `_fulfill_staffos_branding_from_env` | 新增方法 | 从 env 填充 branding | 方法存在；`SystemFeatureModel.branding` 的 4 个字段名未变 |
| 16 | `api/services/system_feature_service.py` | `_fulfill_system_params_from_env` 末尾（紧跟 3） | 追加 | 调用StaffOS Platform登录开关注入 | 调用行仍在该方法内，且仍在 ENTERPRISE 分支之前 |
| 17 | `api/services/system_feature_service.py` | `_fulfill_staffos_portal_access_from_env` | 新增方法 | `STAFFOS_PLATFORM_ENABLED` 打开时，用上游 SSO 字段把登录页变成只有一颗「使用单点登录」按钮，并关掉密码/验证码/第三方登录与注册 | 方法存在；`sso_enforced_for_signin`、`sso_enforced_for_signin_protocol`、`enable_email_password_login`、`enable_email_code_login`、`enable_social_oauth_login`、`is_allow_register` 字段名未变。其他登录方式在这里关掉而不是留给各自的变量：门户单点打开后守卫会让任何不带门户会话的账号在第一个请求就被登出，留着密码表单只会让人登进去又被踢出来。本地管理员的密码入口**不在这里开**（不改 `enable_email_password_login`，也不加字段）：开了门户用户就会看到密码表单、自动 SSO 也不再触发；入口由前端 178 按 `?local=1` 单独画，放行由 177 与守卫决定 |
| 206 | `api/services/feature_service.py` | `is_evaluation_supported` 函数体开头 | 追加 2 行 | `STAFFOS_EVALUATION_ENABLED`（跟随总开关）打开时，社区版也提供上游的 Evaluation：`/features.evaluation_enabled` 为真，智能体详情的「评测」页与评测接口随之可用。上游只在 ENTERPRISE/CLOUD 版本放开它，这里是它唯一的闸门 | 函数仍是 Evaluation 唯一的版本闸门（`grep -rn is_evaluation_supported api/` 只有调用方）；守卫在上游版本判断**之前**；关掉开关后接口回到 404 |
| 207 | `api/clients/agent_backend/request_builder.py` | import 区 | 追加 1 import | 引入 `staffos.hooks`，供 208 使用 | import 仍在 |
| 208 | `api/clients/agent_backend/request_builder.py` | `build_for_agent_app` 与 `build_for_workflow_node` 各自的 `return CreateRunRequest(` 之前 | 各追加 1 行 | `hooks.apply("agent_backend.run_layers", layers, metadata=...)`：运行限制（`staffos.quality.limits`）在这里把 `staffos_limits` 层追加到每个 Agent 运行请求——Agent 应用、工作流 Agent 节点、预览、Managed Agents 与评测都经过这两个方法 | **两处必须都在**：少一处，那一类运行就不受限制且不报错。上游若新增第三个构造 `CreateRunRequest` 的方法，同样要加；`tests/unit_tests/staffos/quality/test_limits.py` 只覆盖过滤器本身，覆盖不到这里 |
| 144 | `api/services/rbac/members.py` | import 区；`RBACService.MyPermissions.get` 的 RBAC 关闭分支；`_legacy_resource_permission_keys_batch` | 追加 1 import + 包裹 2 处 | 无 RBAC 时，`permission_keys` 的应用、智能体与知识库部分由StaffOS Platform授权给出（`hooks.apply("rbac.my_permissions", ...)`，处理器在 `staffos/portal_access/filters.py`），前端按钮因此只显示真能成功的操作 | `MyPermissions.get` 那处传 `app_id`、`dataset_id` 与 `agent_id`；批量那处传 `resource_type` 与 `resource_ids`，取值由 `default_permission_keys` 改为 `permission_keys_by_resource_ids(resource_ids)`——上游的旧快照没有 overrides，两者逐个相同，所以开关关闭时（hook 原样返回）结果与上游一致。**批量那处不能省**：新建/导入/复制应用后的详情、工作流页的 `permission_keys` 都走它，漏掉就是这几处按钮按上游 editor 全亮、点了再 403。知识库的批量也经过这里，同样按授权给键 |
| 149 | `api/services/skill_management_service.py` | import 区；`list_skills` 里 tag 过滤之后、计总数之前 | 追加 1 import + 1 行 | StaffOS Platform打开时 Skill 列表只列本人创建或被授权（可见/可编辑）的（`hooks.apply("skill.list_stmt", stmt)`，处理器在 `staffos/portal_access/filters.py`） | 那一行必须在 `total` 之前：放到分页之后，总数和翻页会把看不到的 Skill 也算进去。按 id 访问的 Skill 路由不靠这里，由 `staffos/portal_access/guard.py` 的 `enforce_skill` 按路径里的 `skill_id` 判定 |
| 154 | `api/services/knowledge/dataset_service.py` | import 区；`get_datasets` 里上游 `if user:`（按 `DatasetPermission` 补部分成员可见）那一段的开头 | 追加 1 import + 改 1 处条件 | StaffOS Platform打开时知识库列表只列本人创建/维护或被授权（可见/可编辑）的（`hooks.apply("dataset.list_stmt", None, stmt=query)`，处理器在 `staffos/portal_access/filters.py`） | 处理器返回 `None` 表示不接管，上游 `if user:` 改成的 `elif user:` 照常走；接管时**必须跳过**上游 only_me/all_team/partial 那段而不是取交集——取交集会让被授权人看不到「仅自己可见」的库。工作区管理员拿到原 `stmt`（全部） |
| 155 | `api/services/knowledge/dataset_service.py` | `check_dataset_permission` 与 `check_dataset_operator_permission` 的 `current_role != OWNER` 条件 | 两处各追加 1 个 `and` 条件 | StaffOS Platform打开时不再按知识库自身的可见设置（仅自己/全员/部分成员）拦人——按 id 访问的知识库路由已由 `staffos/portal_access/guard.py` 的 `enforce_dataset` 按授权判过 | 条件是 `and hooks.apply("dataset.permission_check", True)`：StaffOS Platform关闭时 hook 原样返回 `True`，与上游一致。上游约 46 处调用都经过这两个函数，漏掉任何一处，被授权人都会在详情页里 403 |
| 203 | `api/services/knowledge/dataset_access.py` | import 区；`DatasetAccessService.check_access` 里 `if self._legacy_permissions_enabled:` | 追加 1 import + 1 个 `and` 条件 | 同 155：StaffOS Platform打开时按 id 访问知识库（详情、文档、分段、元数据、数据源、API 密钥等走 `require_accessible`/`check_access` 的路由）不再按知识库自身的可见设置拦人 | 条件是 `and hooks.apply("dataset.permission_check", True)`，StaffOS Platform关闭时与上游一致。上游 #41729 起知识库详情等路由改走这个服务、不再经过 155 的两个函数；漏掉这里，工作区管理员（非 owner）和被授权人打开别人「仅自己可见」的知识库会 403「You do not have permission to access this dataset」 |
| 184 | `api/services/workflow_persistence.py` | import 区；`_handle_graph_run_started` 里保存运行记录之后 | 追加 1 import + 2 行 | 运行总览「停止卡住的运行」：每次工作流 / 对话流运行开始时，把运行 id 和本次请求的 task id 交给 `hooks.emit("workflow.run_started", ...)`，处理器 `api/staffos/ops/stop.py` 的 `remember_task` 在 Redis 里记 48 小时。上游的停止信号（旧的停止标记与 graph engine 命令通道）都按 task id 收，而 task id 不落库，没有这一行就只有发起运行的那个浏览器标签页能停它 | 两行必须在 `self._workflow_execution_repository.save(...)` **之后**，用的必须是 `self._application_generate_entity.task_id`（命令通道的键 `app_task_command_channel_key(task_id)` 就是它）。`hook.emit` 吞掉处理器异常，Redis 出错不会影响运行本身。工作流与对话流共用这个持久化层，所以一处够了；恢复运行（`RESUMPTION`）会再发一次，用新的 task id 覆盖旧的，正是要的 |
| 190 | `api/repositories/application_trace_repository.py` | import 区；`start()` 里构造 `ApplicationTraceRun` 之后、`session.add(record)` 之前 | 追加 1 import + 1 行 | 本地 Agent 轨迹（`docs/staffos/agent-traces.md`）：没配外部追踪服务的应用也照常采集——`hooks.apply("application_trace.run_frozen", record, external_destination=enabled)`，处理器 `api/staffos/traces/collection.py` 把 `not_collected` 改成 `collecting`、打开 Agent span，内容按 `STAFFOS_AGENT_TRACE_CAPTURE_CONTENT` 或该应用的内容窗口决定 | 那一行必须在 `session.add(record)` **之前**、在上游算完 `enabled` 之后：决定随运行一起冻结，晚了就写不进这条记录。配了外部服务的应用（`enabled` 为真）处理器原样返回，冻结结果与上游逐字段相同；开关关闭时同样原样返回。「只在本地采」靠 `provider == ""` 且 `capture_agent is True` 识别，上游自己从不写出这一对（不导出的运行 `capture_agent` 必为假），上游若改了这条规律，190–192 要一起重看 |
| 191 | `api/services/tracing/service.py` | import 区；`deliver()` 里 `trace = self.assemble(run)` 之后、取 `provider_config` 之前 | 追加 1 import + 3 行 | 每棵组装好的轨迹树（Agent 运行，以及 196 采集的工作流运行）写进本地表 `staffos_agent_traces`；只在本地采的运行到此结束、记为 `accepted`（`hooks.apply("application_trace.assembled", False, run=run, trace=trace)`） | 三行必须在 `try` 里、在 `export_trace` 之前：本地写失败时处理器对「只在本地采」的运行抛 `RetryableTraceDispatchError`，靠的正是下面那个 `except` 走上游自己的退避重试；对配了外部服务的运行只记日志、照常导出。没有这三行，只在本地采的运行会被当成「导出到 provider `""`」而记成 `provider_export_rejected` |
| 192 | `api/services/tracing/service.py` | `_status_for_run()` 开头 | 追加 1 行 | 上游日志面板的「外部追踪」那一行读这个状态；只在本地采的运行在这里报 `not_collected`（`hooks.apply("application_trace.status_run", run)`），否则会显示「正在发送至 」后面空着 | 那一行必须是函数第一句，在 `run is None` 判断之前；处理器只把「只在本地采」的运行换成 `None`，其余原样返回。本地轨迹有自己的接口（`api/controllers/staffos/agent_traces_api.py`），不经过这里 |
| 195 | `api/repositories/application_trace_repository.py` | `ingest()` 的逐 span 循环里，`span["attributes"] = safe_attributes(...)` 之后、`if not run.capture_content:` 之前 | 追加 4 行（1 行注释 + 3 行调用） | 本地 Agent 轨迹的系统提示词：只在本地采、且保留内容的运行，`gen_ai.system_instructions` 不按上游 16,000 字符截断（`hooks.apply("application_trace.span_ingested", span["attributes"], raw=value.attributes, run=run)`，处理器 `api/staffos/traces/collection.py` 的 `keep_system_prompt_whole`，格式规整见 `api/staffos/traces/prompt.py`）。组装时 `store.py` 再从批次里读回，按 dify-agent 模型适配器的规则合成「实际发给模型的消息」 | 必须在上游 `safe_attributes` **之后**：处理器只替换这一个属性，其余仍是上游清洗过的结果；`raw` 取 `value.attributes`（未清洗的原值），不要改成 `span["attributes"]`。配了外部服务的运行原样返回——批次就是导出的内容，不能因为本地查看改变发给外部服务的数据。处理器在接收路径上，内部出错时退回上游截断结果、不抛异常 |
| 196 | `api/services/tracing/runtime_bridge.py` | import 区；`freeze_workflow_run()` 里 `OPS_AGENT_TRACE_ENABLED` 判断之后、`try` 之前，原来的 `if not workflow_has_agent_v2(graph_data): return` | 追加 1 import + 改 1 处条件（另 1 行注释） | 应用里的执行轨迹（`docs/staffos/agent-traces.md`）：没配外部追踪服务的应用，工作流 / 对话流的每次运行都冻结采集，不再只限含 Agent v2 节点的图（`hooks.apply("application_trace.workflow_collected", workflow_has_agent_v2(graph_data), entity=entity)`，处理器 `api/staffos/traces/collection.py` 的 `collect_every_workflow_run`）。终态由上游自己的 `CanonicalTraceBuilder` 组装成整棵树——每个节点的输入输出、LLM 节点的提示词与 Token、迭代与循环、Agent 节点里的每次模型请求与工具调用——再经 190–192 写进本地表 | 传进去的仍是上游的判断：处理器只在它为假、开关打开、且应用**没有**外部追踪（`App.tracing` 的 `enabled` 不为真）时改成真；配了外部服务的应用，不含 Agent 的运行照旧走上游的旧导出。这一行在上游 fail-open 的 `try` **外面**，处理器吞掉自己的所有异常、读不到应用时返回假（不采集），不会让工作流起不来。被冻结的运行在 `start()` 里经 190 记成「只在本地采」。每次运行开始时 `start()` 会对应用行加一次短锁（上游给含 Agent 的图本来就这样做） |
| 197 | `api/services/tracing/runtime_bridge.py` | `queue_enabled_at_start()` 的 `return` | 改 1 处返回（另 1 行注释） | 只在本地采的工作流运行一结束就能看轨迹：`hooks.apply("application_trace.queue_enabled", <上游的判断>, app=app)`，处理器 `hand_over_at_once` 对没开追踪开关的工作流 / 对话流应用返回真，`TraceQueueManager` 于是像对开了追踪的应用一样把运行的终态排进 `ops_trace` 队列。没有这一行，终态只能等对账（静置期加一个 beat，半分钟以上），运行面板里一直显示「整理中」 | 处理器只把上游的「假」改成「真」，从不反过来；读的是上游已经取到的 `app`，不多查库。排进队列的终态若找不到冻结的运行（开关中途关掉、冻结失败），上游 `capture_terminal` 返回假，旧导出对没有 provider 的应用什么也不做。聊天、文本生成与 Agent 应用不受影响（Agent 应用的终态本来就由 worker 直接交付） |
| 199 | `api/services/tracing/runtime_bridge.py` | `capture_terminal()` 的 `try` 里、`return _service().capture_terminal(info)` 之前 | 追加 3 行（1 行注释 + 2 行判断） | 聊天、Agent 聊天、文本生成应用的执行轨迹（`docs/staffos/agent-traces.md`）：上游从不采集这三类应用的消息——没有任何地方为它们冻结运行，终态只交给旧导出。没配外部追踪服务时，消息终态到 worker 时由 `hooks.apply("application_trace.message_terminal", False, info=info)` 接走（处理器 `api/staffos/traces/collection.py` 的 `collect_message` → `api/staffos/traces/messages.py`）：此时才经上游 `start()` 冻结（190 记成「只在本地采」），按库里的消息建树——一次模型请求，输入是落库的提示词（系统提示词、检索上下文、历史、问题），Agent 聊天则按 `MessageAgentThought` 逐轮拆成模型请求与工具调用——再 `terminal` + `schedule`，经 191 写进本地表。终态之所以会排进队列，靠的是 197 对这三类模式也返回真 | 两行必须在 `try` **里面**：处理器只把数据库错误往外抛，由下面的 `except SQLAlchemyError` 走上游自己的重试；其余异常处理器自己吞掉、返回假，终态照常交给上游。返回真才跳过上游的 `capture_terminal`；Agent 应用、对话流的消息、配了外部服务的应用、开关关闭时一律返回假，上游行为不变。树在冻结运行**之前**建好，建不出来就不留下一条等不到终态的运行。上游若改了 `MessageTraceInfo` 的字段或 `remap_outer_trace` 的签名，`messages.py` 要一起看 |
| 5 | `web/env.ts` | `clientSchema` | 追加 20 键 | 声明企业总开关、品牌词、入口策略、导航形态、皮肤、默认图标、品牌素材兜底、StaffOS 门户桥接与嵌入导航保留、以及各处显示开关 | 二十个键仍在 schema 中（否则运行时注入失效）；除 `NEXT_PUBLIC_ENTERPRISE_MODE` 外的开关都必须是 `.optional()`——带上 `.default()` 会让「未设置」和「显式 false」不可区分，总开关就推导不出任何东西 |
| 6 | `web/env.ts` | `experimental__runtimeEnv` | 追加 20 项 | 运行时读取映射 | 二十项仍存在且 camelCase 键名与 schema 一致 |
| 45 | `web/env.ts` | `ClientEnvKey` / `DatasetKey` 类型 | 改为导出 | 让 `web/staffos/enterprise-flags` 的开关表在类型上校验变量名 | 两个类型仍以 `export type` 导出；否则开关表里写错的变量名会静默读成「未设置」 |
| 7 | `web/context/i18n.ts` | `defaultDocBaseUrl` | 修改 | 文档基址改为可配置 | `useDocLink` 仍使用 `defaultDocBaseUrl` 作为回退 |
| 9 | `web/app/components/main-nav/index.tsx` | `<HelpMenu />` 挂载点 | 条件渲染 | 隐藏帮助菜单 | 挂载点仍被 `docLinkEnabled` 包裹 |
| 42 | `web/app/components/main-nav/index.tsx` | `<WorkspaceCard />` 挂载点 | 条件渲染 | 隐藏工作空间切换卡 | 挂载点仍被 `workspaceSwitcherEnabled()` 包裹 |
| 56 | `web/app/components/main-nav/index.tsx` | `renderLogo` 的 `<img src>` 三元 | 改为可兜底的取值 | 后端没下发 branding 时，导航左上角改画本镜像自带的企业标识 | `logoSrc` 仍由 `brandLogoSrc(..., 'workspace_logo')` 产出；`aria-label` 仍取 `application_title`（它是纯文本值，前端无内置可兜） |
| 82 | `web/app/components/main-nav/index.tsx` | `<aside>` 属性 | 追加 | 给主导航打上「这块由嵌入方提供」的标记，供 81 的规则命中；StaffOS 门户（仅有顶栏无左侧菜单）下通过 `hostOwnedNavProps()` 保留左侧主导航 | `{...hostOwnedNavProps()}` 仍在 `<aside>` 上。**不要顺手加到 detail sidebar 上**——那是被嵌入的页面自己的侧栏，属于内容不属于宿主 |
| 189 | `web/app/components/main-nav/index.tsx` | import 区；`navGroups` 那一行 | 改 1 import + 1 行 | 导航分组改由 `useMainNavGroups(navItems)`（`web/staffos/main-nav-groups.ts`）产出：`QUERY_CACHE_GATED_NAV_KEYS` 里那几项（资源授权、资源迁移、审计日志、调用日志、运行总览）的显隐读的是查询缓存，服务端的 `getQueryClient()` 每次都是空客户端，算出来的列表必然和浏览器首帧不同；侧栏在所有 Suspense 边界之外，这一处水合不匹配在 Next 16.4 / React 19.3 下不会自愈，整页打开任何控制台路由（输地址、门户菜单直链）都停在骨架屏。hook 用 `useSyncExternalStore` 在服务端与水合时先不画这几项，水合完立即按缓存补上 | `navGroups` 仍由 `useMainNavGroups(navItems)` 产出，而不是直接 `groupMainNavItems`。以后新增读缓存（或读任何服务端拿不到的东西）决定显隐的导航项，必须登记进 `QUERY_CACHE_GATED_NAV_KEYS`；回归测试是 `web/staffos/__tests__/main-nav-shell.spec.tsx` 的「on a full-page load」，它先用空缓存做 SSR、再带缓存水合，断言没有 recoverable error |
| 83 | `web/app/components/detail-sidebar/index.tsx` | 侧栏底部那条 bar 的 `<div>` 属性 | 追加 | 给编辑器左下角的账号入口打上同一个标记——嵌入方页面右上角已经有一个当前用户菜单 | `{...hostOwnedProps()}` 仍在**底部那条 bar 上、不在 `<aside>` 上**：整条侧栏是被嵌入的页面自己的，只有这条 bar 是宿主自带的。标记打在 bar 而不是 `<AccountSection>` 上，因为只藏账号入口会剩下这条 bar 的 padding（一道空白）；代价是 `SHOW_DOC_LINKS=true` 时嵌入态里那个问号也一起没了 |
| 84 | `web/app/components/detail-sidebar/__tests__/index.spec.tsx` | `describe('DetailSidebarFrame')` 末尾 | 追加 1 个 `describe` | 钉住 83：标记只在开关打开时出现，且落在底部那条 bar 上而不是账号按钮上 | 两个用例仍在；断言的是 `closest('[data-staffos-host-owned]')` 不等于账号按钮本身——改成只断言按钮有标记，就盖不住「只藏按钮会剩下一条空 bar」这件事 |
| 163 | `web/features/skills/detail/file-tree.tsx` | import 区；`SkillSidebarAccountFooter` 最外层 `<div>` 属性 | 追加 1 import + 1 处属性 | 技能编辑页左下角的账号入口同 83 打上宿主标记——嵌入门户后右上角已经有当前用户菜单 | `{...hostOwnedProps()}` 仍在 `SkillSidebarAccountFooter` 那条 bar 上（理由同 83：只藏 `<AccountSection>` 会留下一道带上边框的空白）。技能详情页的侧栏是自己写的，不走 `DetailSidebarFrame`，所以 83 盖不到它；上游若改成复用 `DetailSidebarFrame`，这一条随之撤销 |
| 89 | `web/app/components/app-sidebar/app-detail-top.tsx` | import 区与面包屑首个 `<Link href>` | 追加 1 个 import + 1 行取值 | 嵌入态下面包屑那颗房子回到 `/apps` 而不是总览——宿主是按 `src` 驱动这个 frame 的，frame 自己走到 `/` 之后，宿主那两个菜单项再点就什么都不会发生 | `href={homeHref}` 仍在第一个 `<Link>` 上，且 `useBreadcrumbHomeHref('/apps')` 仍在 `if (!expand)` **之前**——挪到提前返回之后就成了条件调用的 hook；传进去的必须是本详情页所属的列表页，写成别的路径只是把断链换个地方 |
| 90 | `web/features/agent-v2/agent-detail/navigation.tsx` | 同 89，参数为 `/agents` | 同 89 | 同 89，智能体一侧 | 同 89。**两处必须同改**：宿主菜单只有应用管理与智能体两个入口，漏掉一处那一侧就照旧回不去 |
| 160 | `web/features/agent-v2/agent-detail/navigation.tsx` | import 区；`AgentDetailSection` 里 `getAgentSectionAccess` 之后 | 追加 1 import + 1 个 hook + 1 行 | StaffOS Platform打开时详情页左侧导航不再列「访问权限」——授权入口挪到了智能体列表卡片右上角的「更多」菜单（见 162），不用进详情就能管 | 那一行仍在 `navigation` 过滤之前；StaffOS Platform关闭时 `usePortalAccessEnabled` 恒为 false，导航与上游一致（RBAC 部署照旧在这里进访问权限页）。路由 `/agents/<id>/access-config` 本身没动，直接打开仍是StaffOS Platform授权页 |
| 91 | `web/features/agent-v2/agent-detail/__tests__/navigation.spec.tsx` | 文件末尾 | 追加 1 个 `describe` | 钉住 90：文档被框住时房子指向 `/agents` | 用例仍在，且 `afterEach` 仍摘掉 `data-staffos-embedded`——留着它会漏进相邻用例，把上游那条「指向 `/`」的断言弄红；89 那一侧的对照用例在 `web/staffos/__tests__/breadcrumb-home.spec.tsx`（企业命名空间，不占台账） |
| 85 | `web/app/signin/components/sso-auth.tsx` | `SSOAuthProps`、组件体末尾、`<Button>` 属性 | 追加 1 个可选 prop + 1 个 effect + 1 个 ref | 让这颗「使用 SSO 登录」可以在挂载时自己按一次 | prop 默认 `false`（**不能改成默认 true**：`webapp-signin` 也渲染这个组件，被 iframe 嵌入的 webapp 是上游自己的功能，不代表外面那层认识当前用户）；effect 里是 `buttonRef.current?.click()` 而**不是直接调 `handleSSOLogin()`**——一来自动路径和手点路径由此不可能走岔，二来直接调会把 `setIsLoading` 拽进 effect 里（`eslint-react/set-state-in-effect`），只能靠改上游那两行来消音；重复触发由 `autoStartedRef` 兜住。本文件不关心「该不该自动登录」，判定在 86 |
| 86 | `web/app/signin/normal-form.tsx` | 组件体末尾、最后一个 `return` 之前 | 追加 1 个 ref + 1 个分支 | 嵌入态下、或 SSO 是唯一登录方式时（StaffOS Platform开启即如此）自动发起 SSO，并且**不闪那一下登录表单**；后者靠调用处传入的 `ssoIsTheOnlyMethod`（没有社交登录、也没有邮箱登录） | 判定必须留在**渲染期**、且必须在上游那几个提前 return（登录探针未回、已登录、license 异常）**之后**——挪进 `useEffect` 就变成先画表单再抽掉（effect 在 paint 之后跑），挪到提前 return 之前则会把这一次自动登录名额浪费在根本不该登录的场景上；`autoSsoSigninRef` 让判定每次挂载只做一次（`claimAutomaticSsoSignin` 一问即占，问两次第二次就是 false）；分支里那颗按钮**必须挂着**（它才是发起跳转的人），并且用的是 `hidden` 属性而不是 `hidden` 类名——jsdom 里没有 Tailwind，类名不会真的隐藏；上游那处 `<SSOAuth>` 挂载点保持原样不带 prop。178 的分支插在本分支**之前**，见 178 |
| 178 | `web/app/signin/normal-form.tsx` | import 区；86 那个分支之前 | 追加 1 import + 1 个分支 | StaffOS Platform开启（SSO 是唯一登录方式）时，`/signin?local=1` 只画邮箱密码表单，给本地管理员绕过门户排查用；不带参数时页面与原来完全一样（判定在 `web/staffos/local-admin-signin.ts`，放行在后端 177 与 `staffos/portal_access/guard.py`） | 分支**必须在 86 之前**：放在后面，`claimAutomaticSsoSignin` 已经在渲染期占掉名额并跳走，表单永远画不出来；也必须在上游那几个提前 return（登录探针、已登录、license）**之后**。`ssoIsTheOnlyMethod` 按 86 同样的口径算（有 SSO、没有社交登录、没有邮箱登录），因此StaffOS Platform之外带 `?local=1` 什么也不改变。表单复用上游 `MailAndPasswordAuth`，`isInvite` 固定 `false` |
| 87 | `web/app/signin/components/__tests__/sso-auth.spec.tsx` | 新增文件 | 新增 | 钉住 85：不传 prop 不自动按、传了只按一次、按下去带上邀请码 |三个用例仍在 |
| 180 | `web/app/(shareLayout)/webapp-signin/page.tsx` | import 区；`WebSSOForm` 开头；`!systemFeatures.webapp_auth.enabled` 分支开头 | 追加 2 import + 1 个 hook 调用 + 2 个提前 return | StaffOS Platform + `STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED` 下，发布页因为缺门户会话被送到这里时（后端 `api/staffos/portal_access/webapp.py` 回 `web_sso_auth_required`），显示「请先登录门户」和回到应用的按钮，而不是上游的「web 登录已禁用」。判定在 `web/staffos/portal-access/webapp-portal-gate.ts`，提示在 `webapp-signin-notice.tsx`，见 [webapp-access-control.md](webapp-access-control.md) | hook 调用必须在组件所有提前 return **之前**（hooks 规则）；两个新分支必须在 `webapp_auth.enabled` 为假的分支**里面**——上游企业版 web 登录打开时一点不碰；判定未出（`undefined`）时画 Loading 而不是上游文字，否则门户用户先看见一闪「已禁用」。回跳用上游的 `navigateAfterWebAppLogin`，**不要**改成 `location.assign(target.href)`：后者不处理 basePath。判定不在StaffOS Platform形态的系统特性下不发请求，所以上游的 `page.spec.tsx` 不受影响 |
| 145 | `web/features/agent-v2/permissions.ts` | import 区；`useAgentPermissions` 的 `canAccessConfig` | 追加 1 import + 1 个 hook + 改 1 处条件 | StaffOS Platform管智能体授权时，「访问授权」入口在 RBAC 关闭下也出现 | 条件仍是 `capabilities.canAccessConfig && (systemFeatures.rbac_enabled \|\| portalAccessEnabled)`；`usePortalAccessEnabled` 在StaffOS Platform关闭时恒为 false（状态接口 404），退回上游行为 |
| 146 | `web/features/agent-v2/agent-detail/access-config/page.tsx` | `AgentAccessConfigPage` | 原函数改名为 `RbacAgentAccessConfigPage`，新增同名分发函数 | StaffOS Platform打开时访问授权页换成按StaffOS Platform人员/组织授权（可见/可编辑）的编辑器（`web/staffos/portal-access/resource-grants.tsx`） | 导出名 `AgentAccessConfigPage` 不变（路由文件照常引用）；StaffOS Platform关闭时原样渲染上游的 RBAC 编辑器 |
| 210 | `web/features/agent-v2/agent-detail/evaluation/page.tsx` | import 区；`AgentEvaluationPage` 的返回值 | 追加 1 import + 包一层 | 用 `StaffOSAgentEvaluation`（`web/staffos/agent-quality/`）包住上游的 `<Evaluation>`：企业模式下多出「重复运行」与「用例集」两个页签，上游评测是第一个页签且原样不动；未开企业模式时只渲染上游组件 | 包裹仍在，`<Evaluation resourceType="agents" ...>` 是它的子节点 |
| 211 | `web/features/agent-v2/agent-detail/monitoring/page.tsx` | import 区；`<AgentTracingConfiguration />` 所在处 | 追加 1 import + 1 个挂载点（与原组件同包在一个 `div` 里） | 智能体监控页的「运行限制」按钮（`AgentRunLimitsButton`）；未开企业模式或无监控权限时返回 `null`，页面与上游一致 | 挂载点仍在追踪配置旁 |
| 150 | `web/app/components/app/access-config/index.tsx` | import 区；`AppAccessConfigPage` 开头与最后一个 `return` 之前 | 追加 2 import + 1 个 hook + 1 个分支 | StaffOS Platform打开时应用的「访问配置」页换成StaffOS Platform授权编辑器（`PortalAccessResourceGrantsPage kind="apps"`），不再是上游的 RBAC 访问规则 | hook 必须在提前 return **之前**调用（hook 顺序）；分支必须在上游那几道检查（应用未加载、Agent 模式、无 `canAccessConfig`）**之后**——入口显隐沿用上游的 `app.acl.access_config`，StaffOS Platform下只有所有者和工作空间管理员拿得到这个键（144 的处理器给的），所以这里不必再判一次 |
| 151 | `web/features/skills/permissions.ts` | import 区；`useSkillPermissions` | 追加 1 import + 1 个可选参数 + 1 个 hook | StaffOS Platform下每个 Skill 有自己的授权：传了 `skillId` 时，工作区的 `skill.*` 键与该 Skill 上实际持有的键（`/staffos/portal-access/skills/<id>/access`）取交集 | 不传 `skillId` 的调用（列表页的新建、导入）与上游完全一致；`usePortalAccessSkillAccess` 在StaffOS Platform关闭时返回 `undefined`、不发请求。加载期间按「什么都没有」处理，免得按钮先亮后灭 |
| 152 | `web/features/skills/detail/page.tsx` | `SkillDetailPage` 里 `useSkillPermissions()` 那一行 | 改 1 行（传入 `skillId`） | 详情页的编辑、发布、删除按当前 Skill 上的授权显示，只读的人看到的就是只读视图 | 调用仍传 `skillId`；漏掉就退回工作区权限，只读的人会看到编辑入口、保存时 403 |
| 161 | `web/features/skills/page.tsx` | import 区；`SkillCard` 的 state 之后、「更多」按钮的显示条件、菜单删除分隔线之前、组件末尾 | 追加 1 import + 1 个 hook + 改 1 处条件 + 2 个挂载点 | Skill 列表卡片的「更多」菜单多一项「访问权限」，打开StaffOS Platform授权弹窗（`web/staffos/portal-access/skill-access.tsx`），不用进详情页。原先挂在详情页「更多」菜单（`web/features/skills/detail/sidebar-actions.tsx`）的那一处已撤回，该文件恢复上游原样 | 菜单项和弹窗**分两处挂**：菜单项在下拉里、点了下拉就卸载，弹窗必须挂在下拉外面才活得下来。显示条件里的 `!!portalAccessAccess.menuItem` 不能丢——只有授权权限、没有编辑/删除且未发布的人，「更多」按钮就整个不出来。只有所有者和工作空间管理员看得到（`can_manage_access`，每张卡片一次 `/access` 请求），StaffOS Platform关闭时两者都是 `null`、不发请求 |
| 187 | `web/features/skills/page.tsx` | import 区；`SkillsToolbar` 的 `useTranslation` 之后、右侧按钮组开头（「导入」之前）；`SkillCard` 末尾（`portalAccessAccess.dialog` 之后） | 追加 2 import + 1 个 `useQueryClient` + 2 个挂载点 | 技能市场（SkillHub，`web/staffos/skill-market/`）：工具栏「技能市场」打开市场抽屉，搜索、选版本、安装；每次进入列表检查已安装技能的更新，卡片右下角显示市场版本，有新版本时「更新到 vX」一键更新（确认框列出引用它的智能体） | 只在StaffOS Platform与 `STAFFOS_SKILL_MARKET_ENABLED` 都开启时出现，否则两个组件都返回 `null`、不发请求。更新检查挂在工具栏入口上——每次进入列表只发一次 `check-updates`，卡片只读缓存；看不到「技能市场」按钮的人（无编辑权限）也照样检查。卡片徽标自己绝对定位在底栏上，**不能挪进卡片的 `<Link>`**（按钮不能嵌在链接里）。`onInstalled` / `onUpdated` 要刷新列表，否则新装的技能、新版本不出现 |
| 162 | `web/features/agent-v2/roster/components/agent-roster-list.tsx` | import 区；`AgentCardActionMenuItemsProps` 与 `AgentCardActionMenuItems`（导出项之后、删除分隔线条件）；`AgentRosterItem` 的 `hasActions`、两处 `<AgentCardActionMenuItems>`、组件末尾 | 追加 1 import + 1 个可选 prop + 1 个菜单项 + 1 个 hook + 改 2 处条件 + 3 个挂载点 | 智能体列表卡片的「更多」菜单与右键菜单多一项「访问权限」，打开StaffOS Platform授权弹窗（`web/staffos/portal-access/grants-entry.tsx`），不用进详情页 | 是否显示看列表里该 Agent 的 `permission_keys` 有没有 `agent.acl.access_config`（StaffOS Platform下由 `agentstudio:agent:grant` 给出，和详情页同一把键），不另发请求；`usePortalAccessGrantsEntry` 在StaffOS Platform关闭时 `onOpen` 为 `undefined`，菜单与上游一致。`hasActions` 里的 `!!portalAccessAccess.onOpen` 与删除分隔线条件里的 `onAccessConfig` 都要在 |
| 172 | `web/app/components/apps/app-card/interactions.tsx` | import 区；`AppCardInteractions` 的 `handleOpenAccessConfig`、组件末尾 | 追加 1 import + 1 个 hook + 改 1 个回调 + 1 个挂载点 | StaffOS Platform打开时，应用卡片（含收藏卡片）菜单里上游原有的「访问权限」不再跳详情页，而是弹出与智能体、Skill 相同的授权弹窗（`web/staffos/portal-access/grants-entry.tsx`） | 菜单项本身仍是上游的（`shouldShowAccessConfigOption`，StaffOS Platform下由 156 放开）；回调里先关菜单再 `queueMicrotask` 开弹窗，与同文件其它弹窗一致。StaffOS Platform关闭时 `onOpen` 为 `undefined`，照旧 `push` 到 `/app/<id>/access-config` |
| 173 | `web/app/components/datasets/list/dataset-card/index.tsx` | import 区；`DatasetCard` 的 `canManageAppTags` 之前、`<OperationsDropdown openAccessConfig>`、组件末尾 | 追加 1 import + 1 个 hook + 改 1 个 prop + 1 个挂载点 | 同 172，知识库卡片一侧 | 弹窗挂在卡片 `div` **外面**（与 `DatasetCardModals` 并列）：挂在里面的话弹窗里的点击会冒泡到卡片的 `onClick`，把人带进详情页。StaffOS Platform关闭时 `openAccessConfig` 照旧跳 `/datasets/<id>/access-config` |
| 174 | `web/app/components/app-sidebar/app-detail-section.tsx` | import 区；`isRbacEnabled` 之后；`navigation` 里访问权限项的条件与 `useMemo` 依赖 | 追加 1 import + 1 个 hook + 改 1 处条件 + 1 个依赖 | StaffOS Platform打开时应用详情左侧导航不再列「访问权限」——入口只在应用卡片菜单（172） | 条件仍是 `supportsResourceAccess && appACLCapabilities.canAccessConfig && !portalAccessEnabled`，依赖数组里的 `portalAccessEnabled` 不能丢（状态接口晚于首屏返回时导航要跟着刷新）。路由本身没动 |
| 175 | `web/app/components/app-sidebar/dataset-detail-section.tsx` | import 区；`isRbacEnabled` 之后；`navigation` 里访问权限项的条件与 `useMemo` 依赖 | 同 174 | 同 174，知识库详情一侧（入口在 173） | 同 174 |
| 176 | `web/app/components/app-sidebar/dataset-info/dropdown.tsx` | import 区；`canShowOperations` 之前；`<Menu showAccessConfig>` | 追加 1 import + 1 个 hook + 1 个局部变量 + 改 2 处引用 | StaffOS Platform打开时知识库详情页「更多」菜单不再有「访问权限」 | `canShowOperations` 与 `showAccessConfig` 都改用局部的 `showAccessConfig`：只改后者的话，只有授权权限的人会看到一个点开是空的「更多」按钮 |
| 156 | `web/utils/permission.ts` | import 区；`getAppACLCapabilities` 与 `getDatasetACLCapabilities` 的 `canAccessConfig` | 追加 1 import + 改 2 处条件 | 应用与知识库的「访问配置」入口在 RBAC 关闭、StaffOS Platform管授权时也显示——上游要求 `isRbacEnabled`，演示环境不开 RBAC 时入口被整个藏掉 | 条件是 `(Boolean(options?.isRbacEnabled) \|\| portalAccessManagesAccess()) && hasResourcePermission(..., AccessConfig, ...)`：**键仍然要有**，StaffOS Platform下只有所有者和工作空间管理员拿得到（144 的处理器给的）。`portalAccessManagesAccess` 读全局 QueryClient 里已有的 system-features 缓存，什么都没加载（上游 spec）时为 false，一处改动覆盖上游三十多个调用方 |
| 157 | `web/app/components/datasets/access-config/index.tsx` | import 区；`DatasetAccessConfigPage` | 追加 3 import；原组件改名为 `RbacDatasetAccessConfigPage`，文件末尾新增同名分发组件 | StaffOS Platform打开时知识库的「访问配置」页换成StaffOS Platform授权编辑器（`PortalAccessResourceGrantsPage kind="datasets"`） | 照 146 的分发写法（而不是 150 的分支）：上游组件在自己的 hook 里就发 RBAC 请求，StaffOS Platform下必须整个不渲染。判定是 `usePortalAccessEnabled() \|\| portalAccessManagesAccess()`，后者让 `/status` 回来之前也不闪出 RBAC 页。默认导出名不变 |
| 158 | `web/app/components/datasets/settings/form/components/basic-info-section.tsx` | import 区；`BasicInfoSection` 开头；「可见权限」那一行的 `<div className>` | 追加 1 import + 1 个 hook + 改 1 处 className | StaffOS Platform打开时知识库设置页隐藏「可见权限（仅自己/全员/部分成员）」——155 之后它不再起作用，留着只会误导 | 用 `hidden` 而不是条件渲染，上游 spec 里按行查找的断言不受影响；StaffOS Platform关闭时 `usePortalAccessEnabled` 恒为 false |
| 147 | `web/service/console/server.ts` | `getConsoleRequestIdentity`、`getServerConsoleRequestHeaders` | 追加 1 个字段 + 1 行 header | 服务端渲染发往 API 的请求带上浏览器的 User-Agent | 网关把会话绑在登录时的 User-Agent 上，API 守卫每个控制台请求都会带着它回网关复核；少了这一行，所有服务端渲染的请求都会被判为门户会话失效而 401 |
| 88 | `web/app/signin/__tests__/normal-form.spec.tsx` | `describe('NormalForm')` 内 | 追加 1 个 `describe` | 钉住 86：直接打开照常显示表单、嵌入时表单一次都不渲染、带 `message` 回来时表单回来、没配 SSO 时不掺和、只有 SSO 时不嵌入也自动登录、只有 SSO 但带 `message` 回来时按钮回来；另钉住 178：只有 SSO 时 `?local=1` 只出密码表单、且不发起也不占用自动 SSO，其他登录方式都在时 `?local=1` 不改变页面 | 八个用例仍在；**「带 message 表单回来」那条是防死循环的**，删了它下次改动就能悄悄把登录页变成一个自己刷自己的转圈页；「表单一次都不渲染」断言的是 `queryByRole(...).not.toBeInTheDocument()` 而**不是**「稍后消失」，改成后者就等于把要修的 bug 写进了测试 |
| 10 | `web/features/agent-v2/roster/page.tsx` | "了解 Agent" 链接 | 条件渲染 | 隐藏文档入口 | 同上 |
| 11 | `web/app/components/datasets/external-api/external-api-panel/index.tsx` | 文档链接 | 条件渲染 | 隐藏文档入口 | 同上 |
| 12 | `web/app/components/datasets/external-api/external-api-modal/Form.tsx` | endpoint 字段文档链接 | 条件渲染 | 隐藏文档入口 | 同上 |
| 18 | `web/app/components/goto-anything/actions/commands/docs.tsx` | `registerSlashCommands` 中 docs/discord 两行 | 条件注册 | 隐藏命令面板里的公网入口 | 两行仍分别被守卫包裹（1.17.1 起上游不再注册 forum，community 改名 discord）；**注册顺序必须保持 docs→discord**，上游 `slash.spec.tsx` 断言了顺序 |
| 111 | `web/app/components/goto-anything/index.tsx` | `pluginSearchEnabled` 的取值与其上的 `useSuspenseQuery` | 追加 1 个条件 | 没有 marketplace 可达的部署里，命令面板不搜插件——`@plugin` 那一栏只能问 marketplace.dify.ai，内网到那儿没有路由，输一个字就转圈到超时 | `enable_marketplace` 仍**参与 `pluginSearchEnabled`**、而不只是被读出来：这一个条件同时管着「不发这个请求」和「不提供这一栏」。取值走 `systemFeaturesQueryOptions()` 的 `select`，**不是企业 flag**——marketplace 开关是上游自己的 `SystemFeatures` 字段，企业侧无须再加一个 |
| 112 | `web/app/components/goto-anything/__tests__/index.spec.tsx` | react-query 的 mock 与 `vi.mock` 区 | 追加 1 行 + 1 个 mock | 让 111 新增的那次查询在用例里有人应答 | `useSuspenseQuery: () => ({ data: true })` 与 `vi.mock('@/features/system-features/client')` 仍**成对存在**：只留前者，真正的 options builder 会去找一个用例里不存在的 QueryClient；只留后者，`useSuspenseQuery` 会真的发起请求 |
| 51 | `web/app/signin/_header.tsx` | `<img src>` 三元 | 改为可兜底的取值 | 后端没下发 branding 时，登录页左上角改画本镜像自带的企业标识 | `logoSrc` 仍由 `brandLogoSrc(..., 'login_page_logo')` 产出；上游若把这段抽成组件，改在组件里包一次即可 |
| 52 | `web/app/signin/layout.tsx` | 版权行挂载点 | 收窄条件 | 移除 © LangGenius 版权行 | 挂载点仍是 `branding.enabled === false && legalNoticesEnabled()`——**两个条件都要在**，去掉前者会让配了 branding 的部署又冒出版权行 |
| 53 | `web/app/signin/normal-form.tsx` | tos/pp 链接所在的 `<div>` | 条件渲染 | 移除「使用即代表您同意 使用协议 & 隐私政策」 | 守卫**必须包在那个 `<div>` 上、不能上提到外层 fragment**——同一个 fragment 里还有「前往初始化页面 设置管理员账户」，那是本部署要留的 |
| 55 | `web/app/components/datasets/create/step-one/components/data-source-type-selector.tsx` | `visibleOptions` 的 filter | 追加两个条件 | 知识库新建向导去掉「同步自 Notion 内容」「同步自 Web 站点」 | 两行仍在 filter 内，且 WEB 一行仍与上游的 `isWebEnabled` 相与（两者独立：一个是有没有配爬虫，一个是通不通外网）|
| 72 | `web/app/(commonLayout)/page.tsx` | `Page` 的返回值 | 分支 | `/` 改渲染企业总览页，取代上游主页 | `enterpriseHomeEnabled()` 分支仍在，且 `<HomePage />` 仍是另一侧的返回值；1.17.1 起这是个服务端组件，标题由 `generateMetadata` 给出，**它必须留在组件外面、两条分支共用一份**（企业总览自己不再声明标题）。企业分支走 `@/staffos/home/entry` 这层 `dynamic(..., { ssr: false })` 客户端壳，直接 import 总览会把它整棵树拽进服务端渲染 |
| 137 | `web/app/(commonLayout)/managed-agents/tokens/page.tsx` | 新增文件 | 新增 | 托管智能体 Token 页的路由 | 文件仍在，且 `enterpriseModeEnabled()` 那道 `notFound()` 仍在渲染之前——**目录是新开的，上游从不往 `managed-agents/` 里写东西，所以这一条不会有合并冲突**，登记它只是因为文件带 `[staffos]` 标记、要让 `staffos_verify.py` 认得。标题走 `generateMetadata`（同 72 的理由：服务端组件），读的是 overlay 键 `staffos.managed.tokens.title`——它由 15 那层 overlay 合进 common，删掉 overlay 这里会渲染出裸键 |
| 138 | `web/app/(commonLayout)/managed-agents/webhooks/page.tsx` | 新增文件 | 新增 | 托管智能体 Webhook 页的路由 | 同 137。这一条起，`managed-agents/` 下每多一页就多一行，全部同型（读总开关 → notFound → 渲染企业命名空间里的页面），**都不是对上游文件的改动**，登记只为过 `staffos_verify.py` 的标记扫描 |
| 139 | `web/app/(commonLayout)/managed-agents/environments/page.tsx` | 新增文件 | 新增 | 托管智能体环境页的路由 | 同 137/138，同型 |
| 140 | `web/app/(commonLayout)/managed-agents/triggers/page.tsx` | 新增文件 | 新增 | 托管智能体定时触发页的路由 | 同 137–139，同型 |
| 141 | `web/app/(commonLayout)/managed-agents/sessions/page.tsx` | 新增文件 | 新增 | 托管智能体会话与事件流页的路由 | 同 137–140，同型。这是该分区最后一页，也是唯一只读的一页 |
| 159 | `web/app/(commonLayout)/resource-access/page.tsx` | 新增文件 | 新增 | 「资源授权」集中管理页的路由（应用/智能体/技能/知识库的StaffOS Platform授权，按资源批量授权、按人员/组织反查），页面本体在 `web/staffos/portal-access/resource-access-center.tsx` | 同 137 同型：读总开关 → `notFound()` → 渲染企业组件。导航入口由 `web/staffos/main-nav-routes.ts` 覆盖层追加在 Managed Agents 之后，只在 `portalAccessManagesAccess()` 为真时显示 |
| 179 | `web/app/(commonLayout)/resource-migration/page.tsx` | 新增文件 | 新增 | 「资源迁移」页的路由（应用/智能体/技能的级联导出与导入、任务记录与日志），页面本体在 `web/staffos/migration/index.tsx`，后端在 `api/staffos/migration/`，设计见 `docs/staffos/resource-migration.md` | 同 159 同型：读总开关 → `notFound()` → 渲染企业组件。导航入口由 `web/staffos/main-nav-routes.ts` 覆盖层追加在资源授权之后，只给工作空间所有者/管理员显示（`resourceMigrationVisible` 读缓存里的工作空间角色）；页面与接口各自再判一次角色 |
| 181 | `web/app/(commonLayout)/audit-logs/page.tsx` | 新增文件 | 新增 | 「审计日志」页的路由（控制台变更、登录与退出、被拦截的发布页访问；按人/事件/结果/日期筛选，导出 CSV），页面本体在 `web/staffos/audit/index.tsx`，后端在 `api/staffos/audit/`，设计见 `docs/staffos/audit-log.md` | 同 179 同型：读总开关 → `notFound()` → 渲染企业组件。导航入口由 `web/staffos/main-nav-routes.ts` 覆盖层追加在资源迁移之后，可见性与资源迁移相同（`auditLogVisible` 复用 `resourceMigrationVisible`）；页面与接口各自再判一次角色，后端开关关闭时页面显示「未开启」而不是报错 |
| 182 | `web/app/(commonLayout)/invocations/page.tsx` | 新增文件 | 新增 | 「调用日志」页的路由（所有应用的每一次运行：来源、状态、耗时、Token、操作人；按应用/人/来源/状态/日期筛选，导出 CSV），页面本体在 `web/staffos/invocations/index.tsx`，后端在 `api/staffos/invocations/`，设计见 `docs/staffos/invocation-log.md` | 同 181 同型：读总开关 → `notFound()` → 渲染企业组件。导航入口由 `web/staffos/main-nav-routes.ts` 覆盖层追加在审计日志之后，可见性与审计日志相同（`invocationLogVisible` 复用 `resourceMigrationVisible`）；页面与接口各自再判一次角色，后端开关关闭时页面显示「未开启」而不是报错 |
| 183 | `web/app/(commonLayout)/ops/page.tsx` | 新增文件 | 新增 | 「运行总览」页的路由（组件健康、此刻在跑什么、告警、全部应用与智能体的运行数据），页面本体在 `web/staffos/ops/index.tsx`，后端在 `api/staffos/ops/`，设计见 `docs/staffos/ops-overview.md` | 同 179 同型：读总开关 → `notFound()` → 渲染企业组件。导航入口由 `web/staffos/main-nav-routes.ts` 覆盖层追加在调用日志之后、归入「接入」分组，只给工作空间所有者/管理员显示（`opsVisible` 与资源迁移共用同一判定）；页面与每个接口各自再判一次角色 |
| 13 | `web/docker/entrypoint.sh` | `NEXT_PUBLIC_SENTRY_DSN` 之前 | 追加 | 透传企业总开关、品牌词与各项覆盖（含 StaffOS 门户桥接与嵌入导航保留） | `NEXT_PUBLIC_ENTERPRISE_MODE` 与三行品牌 export 仍在；十六项覆盖仍走 `staffos_override`，**不能改回 `${X:-默认值}` 形式**——那样未设置的覆盖会带着默认值抵达前端，总开关随即失效 |
| 14 | `api/app_factory.py` | `initialize_extensions` 的 import 与扩展清单 | 追加 | 加载企业扩展层 `ext_staffos` | `ext_staffos` 仍在清单中，且仍排在末位 |
| 73 | `api/extensions/ext_login.py` | `load_user_from_request` 的蓝图判定集合 | 追加 | 让企业控制台蓝图与StaffOS Platform蓝图上的 `login_required` 取得到当前用户 | 集合中仍有 `"staffos_console"` 与 `"staffos_portal_access"`（后者是StaffOS Platform授权接口的蓝图）。**上游若把这个集合换成别的判据**（按 url_prefix、按装饰器），要跟着换——漏掉时企业端点会静默走匿名分支，前端只看到 401 |
| 58 | `web/utils/document-title.ts` | `getApplicationTitle` 的返回值 | 改为可兜底的取值 | 标签页标题在后端没下发时用企业内置名 | 仍走 `brandApplicationTitle(branding ?? {}) ?? DEFAULT_APPLICATION_TITLE`。1.17.1 把标题取值从 `web/hooks/use-document-title.ts` 抽进了这个工具函数，标签页与 `generateMetadata` 两个读者共用它——**兜底必须留在这一个口子上**，分别去改两个读者迟早让两处说出不同的名字。favicon 那一半随上游一起撤了：上游客户端不再换 favicon，那件事整体归 57 在服务端做 |
| 15 | `web/i18n/load-resource.ts` | `loadI18nResource` 返回值 | 包裹 | 语言包过一层 overlay | 仍调用 `applyI18nOverlay`；上游若改为直接返回模块对象，需重新包裹 |
| 19 | `docker/docker-compose-template.yaml` | 三个 shared anchor 与 web 服务的 `env_file` 列表，`./.env` 之前 | 追加 | 加载 `staffos.env` | 四处 `- path: ./envs/staffos.env` 仍存在；运行 `generate_docker_compose` 后 `docker-compose.yaml` 同步生成 |
| 127 | `docker/docker-compose-template.yaml` | 七处：`agent_ssrf_proxy` 的 `volumes` 与 `environment` 末尾、`agent_backend` 的 `environment` 末尾、`agent_ssrf_proxy` 的 `networks` 末尾、`agent_ssrf_proxy` 服务之前的两个服务位（网关与 docker socket 代理）、`networks:` 段末尾、`volumes:` 段末尾 | 追加 | 接入 `staffos-sandbox-gateway`（每 Binding 一个沙箱容器） | ① `DIFY_AGENT_ENTERPRISE_SANDBOX_GATEWAY_*` 三行仍在 `agent_backend` 的 environment 里；② `staffos_sandbox_gateway` 与 `staffos_docker_socket_proxy` 两个服务都仍带 `profiles: [staffos-sandbox]`——**profile 不能去掉**，去掉等于让每个部署都起一个能建容器的服务；③ 网关的 `depends_on` 里仍有 `agent_ssrf_proxy`——那张出网网络是 Squid 声明才被创建的，丢了它网关会因为网络不存在而拒绝启动；④ `agent_ssrf_proxy` 的 networks 仍含 `staffos_sandbox_egress_net`，否则沙箱没有出网路径；⑤ 三张网络仍各自带 **`name:`**——网关通过 Docker API 按网络名挂容器，compose 的项目前缀它解析不了；⑥ `staffos_docker_api_net` 上仍然**只有网关和 socket 代理**——把沙箱接上这张网，沙箱就能自己建容器，整套隔离作废；⑦ 网关的 networks 里仍含 `default`——反向确认通道要靠它够到 `api` 服务，去掉后自动回收会每轮失败（失败即不删，安全但静默）；⑧ 快照卷 `staffos_sandbox_snapshots` 仍挂在 `STAFFOS_SANDBOX_SNAPSHOT_DIR` 上，`STAFFOS_SANDBOX_SNAPSHOT_ENABLED` 的默认值仍是 **`true`**（上游保存草稿每次都抓 Home 快照，默认关掉会让这台部署上的智能体一个都改不了），且 `STAFFOS_SANDBOX_RECONCILE_TOKEN` **没有**从 `INNER_API_KEY` 取默认值；⑨ socket 代理上仍有 `IMAGES: 1`——网关启动时要查/拉沙箱镜像，Engine API 不会隐式拉镜像，关掉后全新宿主机上每次创建都会 404（网关会降级成警告并继续，所以这个故障只在日志里）——那个值在 `envs/staffos.env` 里，env_file 不参与 compose 插值，写了默认值只会静默读成空。改完跑 `generate_docker_compose` 同步 `docker-compose.yaml` ；⑩ `agent_ssrf_proxy` 上仍有 `STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS` 这一行**和**`staffos-egress-allowlist.sh` 那条挂载——两者缺一，出网白名单静默失效（代理照常起、照常放行一切，而控制面那边照样按子集校验拒绝 environment，于是「控制面拒绝的域名其实通得了」）。这一项必须同时写进 `docker/.env`：env_file 不参与 compose 插值 |
| 130 | `docker/ssrf_proxy/docker-agent-entrypoint.sh` | 两个 `write_optional_private_allowlist` 调用之后 | 追加 1 个条件 source + 1 次调用 | 把沙箱出网白名单写进 squid 已经 include 的那份生成文件 | source 仍在两个上游调用**之后**（生成文件是在它们上面创建的，挪到前面等于写进去又被截掉）；仍然带 `if [ -f ... ]` 守卫（挂了旧 entrypoint 而没挂新脚本的部署要能照常启动）；`STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS` 留空时**必须一行都不生成**——生成一条 `deny all` 会让所有既有部署的沙箱在一次没动配置的升级里断网。生成器本体在 `docker/ssrf_proxy/staffos-egress-allowlist.sh`（企业文件，不占台账），由 `test_staffos_egress_allowlist.sh` 直接 source 后钉住 |
| 148 | `web/app/components/header/account-dropdown/index.tsx` | import 区；`MainNavMenuContent` 第二组里 `<AppearanceSubmenu />` 之后 | 追加 1 import + 1 个挂载点 | StaffOS Platform打开时账号菜单多一项「刷新企业权限」（`web/staffos/portal-access/refresh-permissions-menu-item.tsx`），角色在StaffOS Platform里改过之后不用重新登录门户就能生效 | `<PortalAccessRefreshPermissionsMenuItem />` 仍在那一组里。**显隐判定留在组件自己身上**（`usePortalAccessEnabled`，`/status` 404 即关闭），挂载点不加条件——这样StaffOS Platform关闭的部署和上游测试都看不到它，也不会多发一次 `/status`（判定先看 system-features 像不像StaffOS Platform才去问）。上游若把这份菜单拆成别的组件，挂到新组件里「偏好设置」那一组即可 |
| 43 | `web/app/components/header/account-setting/members-page/invite-button.tsx` | `useWorkspacePermissions` 的 enabled 与其后的分支 | 收窄条件 | 修正上游把 `branding.enabled` 当作企业版判据的假设 | 两处都用 `workspacePermissionsGoverned`；上游若改回直接读 `branding.enabled`，成员页会重新报 404 |
| 44 | `web/app/components/header/account-setting/members-page/__tests__/invite-button.spec.tsx` | `renderInviteButton` 的 fixture | 追加 1 字段 | 让用例声明它一直隐含的前提（企业版）| fixture 仍同时给出 `branding.enabled` 与 `deployment_edition`；四个用例本身不需要改 |
| 20 | `web/features/home/home-content/templates-header.tsx` | 模板区"查看更多" | 条件渲染 | 隐藏 marketplace 入口 | 挂载点仍被 `communityLinkEnabled` 包裹 |
| 21 | `web/app/components/integrations/index.tsx` | `DescriptionWithLearnMore` | 条件渲染 | 隐藏集成各分区的"了解更多" | 组件内仍有 `docLinkEnabled` 守卫 |
| 39 | `web/app/components/integrations/index.tsx` | 二级栏那个 `<div>` 挂载点与 `<section>` 首行 | 条件渲染 + 追加 | 主导航拆分后隐藏「集成」二级栏，改由页头上方的操作条承载工具标签、安装入口与权限面板 | 两处**成对**存在：`{!sidebarHidden && <div>}` 与 `{sidebarHidden && <IntegrationsSectionChrome>}`。只剩一处会渲染出空白页或双层导航 |
| 46 | `web/app/components/plugins/plugin-page/install-plugin-dropdown.tsx` | `installMethods` 里的 github 分支 | 条件渲染 | 安装源去掉 GitHub（内网到 github.com 没有路由，点开只会超时）| 该 push 仍被 `githubInstallSourceEnabled()` 包裹；本地包与 marketplace 两个分支未受影响 |
| 47 | `web/app/components/plugins/plugin-page/__tests__/install-plugin-dropdown.spec.tsx` | 用例列表与 `beforeEach` | 追加 1 例 + 1 行清理 | 覆盖 46：企业构建下 github 项消失、本地包仍在 | 新用例仍在；`beforeEach` 仍清掉 `data-enterprise-mode`，否则它会漏进相邻用例 |
| 22 | `web/app/components/integrations/sidebar-actions.tsx` | `IntegrationSidebarUtilityActions` 的 `canDebugger` 分支 | 条件渲染 | 隐藏插件远程调试入口 | `canDebugger && pluginDebugEntryEnabled` |
| 23 | `web/app/components/plugins/plugin-page/debug-info.tsx` | 面板 footer 的"查看文档" | 条件渲染 | 隐藏文档入口 | 同 21 |
| 24 | `web/app/components/header/account-setting/api-based-extension-page/empty.tsx` | 空态文档链接 | 条件渲染 | 隐藏文档入口 | 同 21 |
| 25 | `web/app/components/header/account-setting/api-based-extension-page/modal.tsx` | endpoint 字段说明 | 条件渲染 | 隐藏文档入口 | 同 21 |
| 26 | `web/features/agent-v2/agent-detail/access/page.tsx` | 页头"了解更多" | 条件渲染 | 隐藏文档入口 | 同 21 |
| 27 | `web/features/agent-v2/agent-detail/access/components/service-api-access-card.tsx` | "API Reference" | 条件渲染 | 隐藏文档入口 | 同 21 |
| 28 | `web/features/agent-v2/agent-detail/access/components/web-app-access-card.tsx` | "自定义前端"按钮 | 条件渲染 | 隐藏 GitHub/Vercel 引导 | 挂载点仍被 `communityLinkEnabled` 包裹 |
| 169 | `web/app/components/app/access-point/shared/service-api-card-view.tsx` | import 区；`ServiceApiCardView` 开头；「查阅 API 文档」那组三元 | 追加 1 import + 1 个 hook + 改 1 处条件 | 应用「服务 API」卡片隐藏 API 文档按钮——智能体那张同款卡片早已按 27 隐藏，应用这张漏了 | 同 168 的写法：`!docLinkEnabled ? null : available && apiReferenceUrl ? ...`，不可用时的禁用占位一起藏 |
| 170 | `web/app/components/app/access-point/built-in-access-points/web-app-card.tsx` | import 区；`showCustomize` state 之后；「自定义」按钮 | 追加 1 import + 1 个 hook + 条件渲染 | 应用 Web App 卡片隐藏「自定义」入口，同 28：弹窗教的是 fork GitHub 仓库、部署到 Vercel，外加一条 API 文档链接，内网全都打不开 | 按钮仍被 `communityLinkEnabled` 包裹。`<CustomizeModal>` 本身不动——入口没了它就不会打开 |
| 171 | `web/app/components/app/access-point/deployed-environment-access-points/environment-web-app-card.tsx` | 同 170 | 同 170 | 同 170，部署环境下的 Web App 卡片 | 同 170。**与 170 必须同改**，两张卡片共用同一个 `CustomizeModal` |
| 29 | `web/features/agent-v2/agent-detail/logs/page.tsx` | 页头"了解更多" | 条件渲染 | 隐藏文档入口 | 同 21 |
| 31 | `web/features/agent-v2/agent-detail/configure/components/orchestrate/common/docs-link.tsx` | `DocsLink` 组件体 | 提前返回 | 隐藏 Skill/工具/知识检索/文件/环境变量五处富文本提示里的文档链接 | 组件仍以 `docLinkEnabled` 早返回 |
| 33 | `web/features/agent-v2/agent-detail/configure/components/orchestrate/tools/cli-tool/dialog.tsx` | 对话框底部文档链接 | 条件渲染 | 隐藏文档入口 | 守卫仍在；**假分支必须保留 `flex-1` 占位**，否则右侧按钮会左移 |
| 34 | `web/features/agent-v2/agent-detail/configure/components/preview/header.tsx` | 构建模式提示内的"了解更多" | 条件渲染 | 隐藏文档入口 | 同 21 |
| 185 | `web/features/agent-v2/agent-detail/configure/page.tsx` | import 区；`AgentConfigurePageContent` 的 `previewEnabled` | 追加 1 import + 改 1 处条件 | 社区版开 `ENTERPRISE_MODE` 时智能体编排页的「预览」可用。上游在 COMMUNITY 下把它置灰（「预览仅在 Cloud 和 Enterprise 中可用」），但预览与构建打的是同一个 `agent/<id>/chat-messages`（只差 `draft_type`），后端不看版本，所以只是前端的产品分档 | 条件仍是 `canTestAndRun && agentPreviewEditionAllowed(deploymentEdition)`——`canTestAndRun` 必须留着，函数只摘版本门槛不管权限；总开关关闭时函数等价于上游的 `!== 'COMMUNITY'` |
| 186 | `web/app/components/workflow/nodes/agent-v2/components/agent-orchestrate-panel-content.tsx` | import 区；`previewEnabled` | 追加 1 import + 改 1 处条件 | 同 185，工作流里内联 Agent 节点的编排面板那一侧 | 同 185。**两处必须同改**：漏一处，工作流里打开的编排面板照旧置灰 |
| 204 | `web/features/agent-v2/agent-detail/configure/components/orchestrate/index.tsx` | import 区；`<AgentKnowledgeRetrieval />` 之前 | 追加 1 import + 1 个挂载点 | 智能体编排面板里补回「知识检索」区块（`StaffOSClassicKnowledgeRetrieval`，`web/staffos/agent-classic-knowledge/`），用来绑定工作空间自己的（经典）知识库。上游在 #40679 把这个区块藏起来，又在 #44165 换成只能选 KnowledgeFS 空间的「Agent 知识库」；没部署 KnowledgeFS 的环境那个区块只有一行「尚未启用」和置灰的添加按钮。后端一直在执行经典绑定（`knowledge.sets` → Agent backend 的知识库检索层，`runtime_feature_manifest` 报 `supported_by_legacy_retrieval`），缺的只是创建和编辑入口。智能体详情页与工作流里内联 Agent 节点共用这个面板，一处覆盖两边 | 挂载点仍在 `AgentOrchestrateAddActionsProvider` 与 `AgentBuildDraftChangedKeysProvider` 之内（区块读 composer 的 `knowledgeRetrievals` 与只读上下文）。总开关关闭时组件返回 `null`，上游用例看到的面板不变。合并后若上游重新提供经典知识库入口（找 `selectedDatasets` / `AddKnowledge` 回到 `orchestrate/knowledge/`），撤掉 204、205 和整个目录。对话框是 #44165 之前上游 `knowledge/dialog.tsx` 的原样副本，只去掉了文末文档链接；它依赖的 `workflow/nodes/knowledge-retrieval/components/*`、`validateKnowledgeRetrievals` 改签名时 `tsc` 会报 |
| 205 | `web/features/agent-v2/agent-detail/configure/components/orchestrate/knowledge/index.tsx` | import 区；`AgentKnowledgeRetrieval` 渲染行列表的两处 `retrievals`（判空与 `map`） | 追加 1 import；改 2 处表达式为 `kfsSectionRows(retrievals)` | 配合 204：总开关打开时，上游「Agent 知识库」区块不再列出经典绑定（它们在 203 的区块里列）。不过滤的话同一条绑定出现两次，而且上游那行的编辑按钮会对经典绑定打开 KnowledgeFS 选择框 | **只改渲染用的那两处**：传给 KnowledgeFS 对话框的 `initialBindings` 和 `confirmBindings` 里的 `retrievals` 必须仍是完整列表——那个对话框确认时整份写回，传过滤后的列表会把经典绑定全删掉。总开关关闭时 `kfsSectionRows` 原样返回，与上游逐字等价 |
| 213 | `web/app/components/header/account-setting/constants.ts` | import 区；`ACCOUNT_SETTING_TAB` 与 `ACCOUNT_SETTING_TAB_VALUES` 的末尾 | 追加 1 import + 2 处展开 | 设置弹窗的「系统管理」分组（托管智能体、资源授权、资源迁移、审计日志、调用日志、运行总览）的页签值，来自 `web/staffos/admin-settings/tabs.ts`，与上游页签同表，弹窗的 `activeTab` 才能指向它们 | 两处展开都在字面量末尾；上游增删页签只要不重写这两个字面量就不冲突。页签值不得与上游重名（`ADMIN_SETTING_TAB` 统一带前缀）|
| 214 | `web/app/components/header/account-setting/index.tsx` | import 区；`activeMenu` 计算开头；`activeItem` 的查找；`menuItems` 里 `workspace-group` 之后；`<Suspense>` 内各页面挂载处末尾 | 追加 3 import（页面 `admin-settings`、条目 hook `admin-settings/items`、页签判断 `admin-settings/tabs`）+ 1 个 hook 调用 + 1 个回退分支 + 1 个分组 + 1 个挂载点；`activeItem` 改为在两组里查 | 「系统管理」分组与「工作空间」同级，仅对它有内容的工作空间所有者 / 管理员显示（`useAdminSettingItems` 为空时整个分组不出现）；点击后在弹窗右侧渲染 `AdminSettingPage`。直接以无权限的系统管理页签打开时回退到成员页 | 总开关关闭或非管理员时 `adminSettingItems` 为空，菜单、`activeItem` 与回退逻辑与上游一致。合并时注意上游对 `menuItems` 分组结构或 `activeMenu` 回退链的改动 |
| 198 | `web/app/components/workflow/run/external-trace-row.tsx` | import 区；`ExternalTraceRow` 的定义处 | 追加 1 import；上游函数改名 `UpstreamExternalTraceRow`（不再导出），同名导出一个 8 行的包装 | 应用里的执行轨迹入口：上游显示「外部追踪」那一行的每个地方——应用日志里工作流 / 对话流的运行详情、编辑器的试运行与运行历史、追踪页里每个 Agent 节点、节点的上次运行、智能体日志——都紧跟一行「执行轨迹」（`LocalTraceRow`，`web/staffos/agent-trace/`），点开是本地轨迹查看器。一处包住全部入口，取代原 193（智能体日志面板里单独加的那一行，已撤，该文件恢复为上游原样） | 包装必须仍叫 `ExternalTraceRow`、原样转交 `props`，上游各调用处不用改；上游函数体一字未动。`LocalTraceRow` 在上游构建（`ENTERPRISE_MODE` 关）、开关关闭、这次运行没采到时都不渲染，前两种情况连请求也不发，上游自己的用例看到的仍是上游那一行。同一运行面板里各行都按运行查（共用一个请求），节点那一行在树里找到自己的 span 再计数；树里没有这个节点时不出这一行 |
| 200 | `web/app/components/base/prompt-log-modal/index.tsx` | import 区；标题栏之后、`<Card>` 所在的滚动区之前 | 追加 1 import + 1 个挂载点 | 聊天与文本生成消息的「提示词日志」顶部多一行「执行轨迹」（`MessageTraceRow`，`web/staffos/agent-trace/`），点开是本地轨迹查看器。调试预览与应用日志（见 202）共用这个弹窗 | `MessageTraceRow` 在上游构建（`ENTERPRISE_MODE` 关）、拿不到应用或消息 id、这条消息没采到时都不渲染，前两种情况连请求也不发。这个弹窗没有 `appId`，行内从页面路由 `/app/<appId>/...` 取。弹窗靠 `useClickAway` 关闭，查看器 `DialogContent` 上的 `stopPropagation` 让里面的点击传不到 document |
| 201 | `web/app/components/base/agent-log-modal/index.tsx` | import 区；`detailContent` 里 `<AgentLogDetail>` 之前 | 追加 1 import + 1 个挂载点 | 同 200，Agent 聊天消息的「Agent 日志」（浮层与非浮层两种形态共用 `detailContent`） | 同 200；这里有 `appId`，直接传进去 |
| 202 | `web/app/components/app/log/conversation-detail.tsx` | import 区；`DetailPanel` 里 `isAdvanced` 之后；两处 `<Chat onOpenLog>` 与文本生成的 `<TextGeneration>` | 追加 1 import + 1 个常量；改 2 处 `onOpenLog`、追加 1 处 `onOpenLog` | 应用日志里，聊天、Agent 聊天、文本生成的每条回答也有「日志」按钮（上游只给对话流），打开的是上游自己的提示词日志 / Agent 日志弹窗，顶部带 200 / 201 的「执行轨迹」一行 | `openLog` 在对话流时与上游相同；只有 `enterpriseModeEnabled()` 为真时才对其余模式打开，上游构建下三处与原来逐字等价。弹窗选择仍是上游的 `logKind`（有 `workflow_run_id` → 对话流日志，有 `agent_thoughts` → Agent 日志，否则提示词日志）|
| 59 | `web/app/components/workflow/nodes/_base/components/help-link.tsx` | `HelpLink` 组件体 | 提前返回 | 隐藏工作流节点面板头部的帮助文档链接 | 组件仍以 `docLinkEnabled` 早返回 |
| 60 | `web/app/components/workflow/node-actions-menu/use-node-actions-menu-model.ts` | `helpLinkUri` 返回值 | 条件渲染 | 隐藏节点右键/下拉菜单中的"查看文档" | 返回值仍被 `docLinkEnabled` 守卫；`dropdown-content.tsx` 与 `context-menu-content.tsx` 两处消费者均不需改动 |
| 61 | `web/app/components/datasets/external-knowledge-base/create/InfoPanel.tsx` | InfoPanel 中的两处文档链接 | 条件渲染 | 隐藏外部知识库创建页侧栏的文档入口 | 同 21 |
| 62 | `web/app/components/datasets/external-knowledge-base/create/index.tsx` | `connectHelper.helper4` 文档链接 | 条件渲染 | 隐藏外部知识库创建表单中的"阅读帮助文档"链接 | 守卫仍在；**假分支必须保留文本 span**（否则句子中间会缺一个词）|
| 63 | `web/app/components/datasets/create/step-three/index.tsx` | 侧栏"了解更多"链接 | 条件渲染 | 隐藏知识库创建第三步侧栏的文档入口 | 同 21 |
| 64 | `web/app/components/datasets/create/step-two/components/indexing-mode-section.tsx` | 检索设置"了解更多"链接 | 条件渲染 | 隐藏知识库创建第二步检索设置的文档入口 | 同 21 |
| 65 | `web/app/components/datasets/no-linked-apps-panel.tsx` | "查看文档"链接 | 条件渲染 | 隐藏知识库无关联应用面板的文档入口 | 同 21 |
| 66 | `web/app/components/datasets/settings/form/components/indexing-section.tsx` | 分块结构与检索设置两处"了解更多" | 条件渲染 | 隐藏知识库设置页的文档入口 | 同 21 |
| 67 | `web/app/components/datasets/hit-testing/modify-retrieval-modal.tsx` | 检索设置"了解更多"链接 | 条件渲染 | 隐藏知识库命中测试修改检索弹窗的文档入口 | 同 21 |
| 164 | `web/app/components/datasets/extra-info/service-api/card.tsx` | import 区；`ServiceApiCard` 底部「API 文档」`<Link>` | 追加 1 import + 1 个 hook + 条件渲染 | 隐藏知识库列表页「服务 API」卡片里的文档入口（指向 docs.dify.ai 的 `/api-reference/guides/knowledge`） | 同 21；隐藏后底部只剩「API 密钥」 |
| 165 | `web/app/components/datasets/extra-info/api-access/card.tsx` | import 区；`Card` 底部分隔线与「查阅 API 文档」`<Link>` | 追加 1 import + 1 个 hook + 条件渲染 | 隐藏知识库详情侧栏「访问 API」弹层里的文档入口 | 同 21；**分隔线要和链接一起包进守卫**，否则开关下方多出一条孤立的横线 |
| 166 | `web/app/components/datasets/create/embedding-process/index.tsx` | import 区；`ActionButtons` 的「Access the API」`<Link>` | 追加 1 import + 1 个 hook + 条件渲染 | 隐藏知识库上传文档处理完成页的 API 文档按钮（同样指向 `/api-reference/guides/knowledge`） | 同 21；右边的「前往文档」按钮不受影响 |
| 167 | `web/app/components/datasets/documents/create-from-pipeline/processing/embedding-process/index.tsx` | import 区；组件体里 `apiReferenceUrl` 之后；「Access the API」`<Link>` | 同 166 | 同 166，知识流水线建库的处理完成页 | 同 166 |
| 168 | `web/app/components/rag-pipeline/components/rag-pipeline-header/publisher/popup.tsx` | import 区；`apiReferenceUrl` 之后；「访问 API 参考」那组三元 | 追加 1 import + 1 个 hook + 改 1 处条件 | 隐藏知识流水线发布弹层里的 API 文档入口 | 条件是 `!docLinkEnabled ? null : publishedAt ? <Link> : <Button disabled>`——**未发布时的禁用占位也要一起藏**，不能写成 `publishedAt && docLinkEnabled ? ...`，那样开关关闭时会落到禁用按钮那一侧 |
| 68 | `web/app/components/workflow/nodes/knowledge-base/components/retrieval-setting/index.tsx` | 检索设置"了解更多"链接 | 条件渲染 | 隐藏工作流知识库节点检索设置的文档入口 | 同 21 |
| 69 | `web/app/components/app/configuration/dataset-config/settings-modal/retrieval-section.tsx` | `InternalRetrievalSection` 中的"了解更多"链接 | 条件渲染 | 隐藏应用配置-数据集设置弹窗的检索设置文档入口 | 同 21 |
| 70 | `web/app/components/detail-sidebar/index.tsx` | `SecondarySidebarHelpMenu` 组件体 | 提前返回 | 隐藏应用/智能体编辑界面与知识库页面左侧栏底部的问号帮助菜单 | 组件仍以 `docLinkEnabled` 早返回；折叠态与展开态两处调用点都不需改动 |
| 71 | `web/app/components/workflow/node-actions-menu/shared.tsx` | `NodeActionsMenuAbout` 组件体中的 author 行 | 条件渲染 | 隐藏节点右键/下拉菜单关于面板中的"Created By Dify"作者信息 | 守卫仍在；`dropdown-content.tsx` 与 `context-menu-content.tsx` 两处消费者均不需改动 |
| 40 | `web/app/components/tools/provider/create-entry-card.tsx` | 卡片底部链接条 | 条件渲染 | 一处守卫盖住两张创建卡的文档链接：MCP 的"了解更多关于 MCP 服务集成的信息"与 OpenAPI 的"了解 Swagger API 作为工具" | 守卫仍在；**假分支必须把按钮改成 `h-full`**，否则卡片底部空出 36px |
| 41 | `web/app/components/tools/provider/empty.tsx` | 工作流空态底部链接 | 条件渲染 | 隐藏"需要帮助？了解如何将工作流发布为工具" | 同 21 |
| 118 | `web/app/components/main-nav/types.ts` | `MainNavItem` | 追加 1 字段 | 给每个导航项一个稳定标识，供 35 的 overlay 分组用 | `key: string` 仍在。分组不能按 `href` 或 `label` 认项——前者在子路径部署下带前缀，后者是 i18n 键翻出来的文案 |
| 35 | `web/app/components/main-nav/routes.ts` | `MAIN_NAV_ROUTES` 的定义与导出 | 改名+包裹 | 主导航经企业 overlay 输出，把「集成」拆成模型服务与工具两项 | 数组仍名为 `UPSTREAM_MAIN_NAV_ROUTES`，且 `MAIN_NAV_ROUTES` 仍由 `applyMainNavOverlay` 产出；**数组字面量内部不得有企业改动**，冲突应只发生在数组内容上 |
| 48 | `web/app/components/base/app-icon/index.tsx` | `isValidImageIcon` 与 `<img src>` | 补齐分支 | 让 `link` 类型的图标真的画出来——上游在 `AppIconType` 里声明了它，却只渲染 `image`；同时给自带素材补上部署的 base path | 两处成对存在：`resolveIconUrl` 仍参与 `isValidImageIcon`，`<img>` 仍用 `resolvedImageUrl`，只改一处会让 link 图标退回 emoji 分支、把 URL 当文字画出来。另外 `resolveShippedIconUrl` **必须包在 `imageUrl || linkIconUrl` 整个表达式外面**——智能体那几个界面是自己把 `link` 映射成 `image` 再走 `imageUrl` 下来的，只包 link 那一侧，它们的图标就还是没前缀 |
| 49 | `web/app/components/app/create-app-modal/index.tsx` | `appIcon` state 的初值与两处图标三元 | 改为可覆盖的默认 | 新建应用默认工作流图标 | 初值仍是 `enterpriseDefaultAppIcon() ?? {上游 emoji}`；两处三元仍以 `type === 'image'` 判断——写回 `type === 'emoji' ? icon : fileId` 会让 link 分支取到 undefined，图标变空 |
| 50 | `web/features/agent-v2/roster/components/create-agent-dialog.tsx` | `agentIcon` state 的初值 | 改为可覆盖的默认 | 新建智能体默认机器人图标 | 初值仍是 `enterpriseDefaultAgentIcon() ?? defaultAgentIcon`。1.17.1 起对话框每次打开都重新挂载，`resetForm` 那一处随上游一起没了，只剩这一处 |
| 119 | `web/app/components/base/loading/index.tsx` | `<svg>` 整块 | 换画法 | 全站加载动画换成中性转圈：上游那四个方块是 Dify 蓝（`#1C64F2` 写死在 path 上），在企业皮肤里是整个界面唯一一处露出上游品牌色的地方 | `stroke="currentColor"` 仍在两个图元上——**颜色必须继承而不是写死**，写死就等于把 Dify 蓝换成另一个同样不跟皮肤走的颜色；`className="spin-track"` 仍在，它是 120 的挂点 |
| 120 | `web/app/components/base/loading/style.css` | 整个文件 | 换实现 | 配合 119：四个方块的透明度轮播换成整体旋转 | `.spin-animation` 的 `color` 仍取 `--color-text-tertiary`（皮肤变量，带一个字面量兜底给没有皮肤的构建）；`prefers-reduced-motion` 那段仍在——上游有，换实现时很容易顺手删掉 |
| 36 | `web/types/i18n.d.ts` | `Resources` 类型合成 | 追加交叉类型 | 让 i18n overlay 注入的 `staffos.*` 键在类型上可见 | `StaffOSOverlayResources` 仍在 `Resources` 的交叉项中；上游若重构 `PluralBaseResources`，按同样方式并入即可 |
| 37 | `web/app/styles/tailwind-core.css` | `@import '@langgenius/dify-ui/styles.css'` 之后 | 追加 import | 引入企业皮肤（墨绿/暖白）| 该 import 仍在 dify-ui 之后、`manual-light.css` 之前；**顺序即优先级**，移到前面皮肤会被上游变量覆盖而静默失效 |
| 38 | `web/app/layout.tsx` | `<html>` 属性与 `ThemeProvider` | 追加 2 处 | 用 `data-staffos-skin` 圈定皮肤作用域，并把主题钉在 light | 两处仍在；皮肤关闭时 `<html>` 上不应出现该属性，`forcedTheme` 也不应出现在 `ThemeProvider` 的 props 里——1.17.1 的 `exactOptionalPropertyTypes` 不收 `forcedTheme={undefined}`，所以它是条件写进 props 对象的，别退回写在 JSX 上 |
| 57 | `web/app/layout.tsx` | `<head>` 内一整段 manifest / theme-color / apple-touch-icon / icon link，以及 `generateMetadata` 的 favicon | 追加 + 改为可兜底的取值 | 浏览器标签页、PWA 安装、iOS 主屏图标改用企业素材 | 整段仍由 `{brandAssets.manifest && (…)}` 守着，favicon 那一处仍走 `brandFaviconSrc(branding ?? {})`。**1.17.1 起这一条的性质变了**：上游自己不再渲染任何 icon 标签（favicon 改从 `generateMetadata` 下发，其余的删了），所以这里从「覆盖上游字面量」变成了「没有企业素材就一个标签都不加」——**别再往里补上游字面量作兜底**，那等于把上游删掉的标签又请回来。这些标签是服务端渲染的，写死任何一个都会在客户端代码跑起来之前把 Dify 图标请求出去 |
| 81 | `web/app/layout.tsx` | `<head>` 末尾（`<ReactScanLoader />` 之前）及 `<ThemeProvider>` 内 | 追加 | 被别的系统 iframe 嵌入时隐藏控制台自己的宿主组件；并挂载 StaffOS 同源门户桥接 `<StaffosPortalBridge />`（未开 `NEXT_PUBLIC_STAFFOS_PORTAL_BRIDGE` 时为空操作） | `embeddedConsoleEnabled()` 守卫里的 `<style>` 与 `<script>` 仍在 `<head>` 里，`<StaffosPortalBridge />` 仍在 `<ThemeProvider>` 内。**前者必须留在 `<head>`**：这件事只有浏览器知道答案，服务端渲染不出来，交给 React 判断就会先画出整条导航、几秒后再抽掉，整页横向重排一次 |
| 216 | `web/app/(commonLayout)/hydration-boundary.tsx`、同目录的 `__tests__/hydration-boundary.spec.tsx` | 工作区预取前 | 条件跳转 | StaffOS 首次进入、没有工作室访问或刷新凭证时，携带当前路径进入登录页 | 已有凭证继续走原有校验和刷新。测试应验证首次进入不预取受保护数据 |
| 217 | `web/app/(auth)/signin/` 下的 `page.tsx`、`sign-in-page.tsx`、`normal-form.tsx`、`__tests__/enterprise-signin.spec.tsx` | 服务端预取和登录表单 | 传递是否查询用户资料的布尔值 | 与 216 共用 `web/staffos/staffos-session.server.ts`，首次单点登录前不发资料请求 | 不传递凭证值。保留邀请、手动登录和失败冷却，不影响其他部署 |
| 72 | `web/app/__tests__/layout.spec.tsx` | 文件顶部 import 区与两个用例的首行 | 改为静态 import | 把 `RootLayout` 的模块图搬出 5s 测试超时 | 顶部仍是 `import RootLayout, { generateMetadata } from '../layout'`（1.17.1 起该文件也测 `generateMetadata`），两个用例里不再有 `await import('../layout')`；断言一个字都没改 |
| 73 | `web/app/components/main-nav/__tests__/index.spec.tsx` | `describe('MainNav')` 开头 | 追加 1 个 `beforeAll` | 预载 `web-apps-section` 这个 `dynamic()` 分块，别让它去挤 `findBy*` 的 1s | `beforeAll` 仍在且仍 `await import('../components/web-apps-section')`；那 1400 行断言仍未改动 |

> 72–73 不是企业定制，是两处测试计时修复，登记只因为规则 1 不允许台账外存在上游改动。
> 两个用例都在用一个墙钟超时去等 Vite 的按需转译：`app/__tests__/layout.spec.tsx` 在用例体里
> `await import('../layout')`（145 个模块，空载单进程就要 1.7s+），记在 5s 的 testTimeout 上；
> `main-nav/__tests__/index.spec.tsx` 用 `findByRole` 的 1s 去等 `dynamic()` 分块落地。
> 单跑都够，308 个文件 18 线程一起跑时转译排队，两者都超时——**跟企业层无关**：
> `MainNav` 背后 223 个模块里企业模块占 8 个（全是叶子，不带 npm 依赖），
> `app/layout.tsx` 的 24 个 import 里企业占 2 个。教训二的写法仍然成立。
> 两处改动都是把加载成本挪出断言的时钟，不是调大超时，因此上游若自行修掉可直接采用上游版本。
| 74 | `.dockerignore` | `*.md` 之前 | 追加 3 行 | 把本地 env 文件挡在构建上下文外——`next build` 会加载 `web/.env` 并把里面的 `NEXT_PUBLIC_*` 连空值一起固化进产物，运行时再也覆盖不掉 | 三行仍在，且 `!**/.env.example` 排在 `**/.env.*` 之后（否则模板文件一起被排除）；`web/Dockerfile` 与 `api/Dockerfile` 各有同名忽略文件已覆盖此事，本条只保住回落到根文件的 `.cn` 变体与 agent 镜像 |
| 121 | `Makefile` | `build-web` 目标及其上方 | 追加 2 个变量 + 改 1 条命令 | 让 `make build-web` 能挑 `.cn` 配方，并允许把 basePath 直接烘进镜像 | `WEB_DOCKERFILE ?= web/Dockerfile` 与 `NEXT_PUBLIC_BASE_PATH ?=` 仍在，且 `docker build -f $(WEB_DOCKERFILE)`。两个变量都是**空/上游值兜底**，不传就是上游行为；`--build-arg BUILD_BASE_PATH` 只在显式传值时出现，否则镜像里留的是 75 的占位符 |
| 122 | `api/Dockerfile.dockerignore` | 文件末尾 | 追加 2 行 + 删 1 行 | 把本地 venv 挡在构建上下文外 | `api/.venv/` 与 `**/.venv/` 仍在**文件末尾**——它们必须排在上游那条 `!api/**` 重新包含之后，提到前面就会被重新包含盖掉。Windows 上 uv 会在 `api/.venv/lib64` 建一个 `IO_REPARSE_TAG_AF_UNIX` 项，BuildKit 打不开它，构建直接报 `error from sender` |
| 126 | `web/Dockerfile.dockerignore` | 文件末尾 | 追加 1 行 | 把本机 workspace 包的 `node_modules` 挡在构建上下文外 | `packages/**/node_modules` 仍在**文件末尾**——同 122，它必须排在上游那条 `!packages/**/` 重新包含之后。上游是按 workspace 逐个列 `node_modules` 的（根、`web`、`e2e`、`sdks/nodejs-client`），唯独漏了 `packages/*`；开发机上跑过 `pnpm install` 之后，`packages/*/node_modules` 里是一堆指向宿主 checkout 的**绝对**软链（Windows 上是 `E:/...`），而 builder 阶段的 `COPY . .` 排在 `COPY --from=packages` 之后，正好把这些断链盖到 pnpm 刚装好的那份上。1.17.1 起 `web/service/console` 经 `packages/contracts/generated` 取契约，症状就是 `pnpm build` 报 `Can't resolve '@orpc/contract'`——**CI 的干净 checkout 里不复现，只在本机打包时炸**，所以别按「上游能过」结论回退。`.cn` 副本由 mirrors 检查保证同步 |
| 75 | `web/Dockerfile` | builder 阶段的 `BUILD_BASE_PATH` 与两个 API 前缀；runner 阶段的产物拷贝之后 | 改默认值 + 追加 | 一个镜像同时服务根部署与子路径部署：basePath 与两个 API 前缀在构建期打成 `/__BASE_PATH__` 占位符，启动时按 `.env` 填实 | `ARG BUILD_BASE_PATH="/__BASE_PATH__"` 仍在；两个 `NEXT_PUBLIC_*_PREFIX` 仍由 `$BUILD_BASE_PATH` 派生——**上游若把 `ENV NEXT_PUBLIC_API_PREFIX=/console/api` 加回来，排在后面就会赢**，子路径部署的前端随即退回不带前缀的 API 地址；runner 阶段的 `basepath-files.txt` 与 `stamp-basepath.js` 两行仍在 |
| 76 | `web/Dockerfile.cn` | 同 75 | 同 75 | 同 75，镜像源变体 | 同 75。**两份 Dockerfile 必须同改**：只改一份，`.cn` 构建出的镜像里没有占位符也没有文件清单，启动时的填实步骤直接跳过，子路径部署下资源全 404 |
| 77 | `web/docker/entrypoint.sh` | 品牌变量段之前 | 追加 + 删除 | 启动时把 `NEXT_PUBLIC_BASE_PATH` 写进构建产物；并删掉两个在构建期就已固化、启动时再 export 也无效的前缀 | 填实那三行仍在（`basepath-files.txt` 判空 → `node /app/stamp-basepath.js` → 落 `.basepath-applied` 标记）；**`export NEXT_PUBLIC_API_PREFIX=` 与 `export NEXT_PUBLIC_PUBLIC_API_PREFIX=` 不得回来**——`NEXT_PUBLIC_` 变量在构建期有值就会被内联成字面量，启动时赋值只动了环境变量、动不了 bundle，却会让人以为 `CONSOLE_API_URL` 正在决定浏览器请求的地址 |
| 78 | `docker/nginx/conf.d/default.conf.template` | `location /explore`、`location /` 及 `${ACME_CHALLENGE_LOCATION}` 之前 | 追加 3 行 | 带前缀的 API location 占位符（`${BASE_PATH_CONFIG}`）以及网关剥离前缀后的前端重写占位符（`${BASE_PATH_WEB_REWRITE}`） | `${BASE_PATH_CONFIG}` 与 `${BASE_PATH_WEB_REWRITE}` 仍在。它们与 79 **成对存在**：前者承接带前缀的 API 路径，后者在 `NGINX_REWRITE_STRIPPED_BASE_PATH=true`（如 StaffOS `platform-gateway` 的 `StripPrefix=2`）时为 Next.js 补回 `NGINX_BASE_PATH` |
| 79 | `docker/nginx/docker-entrypoint.sh` | 生成 `default.conf` 的 envsubst 之后 | 追加 | `NGINX_BASE_PATH` 非空时渲染 `basepath.conf.template` 填进 `${BASE_PATH_CONFIG}`；同时在 `NGINX_REWRITE_STRIPPED_BASE_PATH=true` 时生成 `${BASE_PATH_WEB_REWRITE}` | 这段仍在 `env_vars=$(printenv ...)` **之后**——提前会让多行的 `BASE_PATH_CONFIG` 被 `printenv` \| `cut` 读成一串变量名，其中 `$socket_io_upstream` 随即被上一趟 envsubst 清空；第二趟 envsubst 仍只点名 `${BASE_PATH_CONFIG},${BASE_PATH_WEB_REWRITE}`，改成 `"$env_vars"` 全量替换会把 Nginx 自己的 `$变量` 一起吃掉 |
| 80 | `api/controllers/console/flask_admission.py` | `console_email_registration_admission` 里 `check_registration_features` 的函数体开头 | 前置守卫 | 邮箱自助注册端点与 `ALLOW_REGISTER` 解绑：企业部署下 `/console/api/email-register/*` 一律 403 | 守卫仍在 `check_registration_features` **内部**且仍是 `abort(403)` 早返回。它漂到相邻的哪个装饰器里都照样读得通、却什么也没护住——而放行网关建号（见 110）正好就是会把这三个端点顶开的那件事。1.17.1 把这个装饰器从 `api/controllers/console/wraps.py` 搬进了本文件、函数体也换成了 `SystemFeatureService` 的一组判据，所以这个守卫是重新贴上去的，不是跟着 diff 挪过来的 |
| 104 | `api/services/app_service.py` | import 区；`_build_app_list_filters` 的最后一个 `return` | 追加 1 import + 包住返回值 | 数据分域：把四个应用列表面（工作区应用、智能体、最近打开、收藏）一次收窄到「自己创建或自己维护的」 | `hooks.apply("app.list_filters", filters)` 仍是该方法**最后一个** `return` 的返回值。上面还有一个 `return []`（标签一个都没命中时的空结果）走的是另一条路，apply 挪到它之前就等于对分页列表整体失效；四个列表面全从这一个方法取过滤条件，所以这一处漏了就是全漏 |
| 105 | `api/controllers/console/app/wraps.py` | import 区；`get_app_model` 装饰器内、`if not app_model` 之前 | 追加 1 import + 1 行 | 数据分域：别人的应用在 `/apps/<app_id>/**` 上读成不存在 | `hooks.apply("app.visible", app_model)` 仍在 `get_app_model` 里、且仍在 `raise AppNotFoundError()` **之前**。放进两个 `_load_app_model*` 里也等价，**放进 `get_app_model_with_trial` 就是错的**——那条路加载的是跨租户的试用与推荐应用，收窄它会让探索页的模板集体 404 |
| 177 | `api/controllers/console/auth/login.py` | import 区；`LoginApi.post` 开头、调 `login_with_password` 之前 | 追加 1 import + 1 个判断 | StaffOS Platform开启时只有本地管理员（未绑定StaffOS Platform用户、且是某个工作区 owner/admin 的账号，见 `staffos/portal_access/local_admin.py`）能用密码登录，其他邮箱即使密码正确也按 `AuthenticationFailedError` 拒绝；开关关闭时原样交给上游 | 判断必须在 `login_with_password` **之前**（拒绝的邮箱不进上游，本地管理员的照常走上游的限流与密码校验），且仍挂在 `@email_password_login_enabled` 之下——上游的 `ENABLE_EMAIL_PASSWORD_LOGIN` 照旧整体生效，本处只收窄、不放宽。拒绝用的是与密码错误相同的错误，**不要改成 403**，否则接口会告诉人哪些邮箱是本地管理员 |
| 106 | `api/services/agent/roster_service.py` | import 区；`_build_roster_agents_stmt` 的 return；`get_agent_app_model`、`_get_runtime_resolvable_agent`、`_get_agent` 三处取到 Agent 之后 | 追加 1 import + 4 处包装 | 数据分域：花名册、工作流邀请选择器，以及所有按 agent_id 进来的路由 | 四处 `hooks.apply` 仍在。`_build_roster_agents_stmt` 那处同时管着 `list_roster_agents` 与 `list_invite_options`——上游若给邀请选择器另起一条语句，这里过了、那边照样整个工作区可见；`_get_runtime_resolvable_agent` 是运行时解析与 `peek_authz_app_id` 的共同入口，漏了它详情、日志、统计一起漏 |
| 107 | `api/services/agent/composer_service.py` | import 区；`_require_agent` 与 `_get_agent_if_present` 取到 Agent 之后 | 追加 1 import + 2 处包装 | 数据分域：编排面（build-draft、publish、版本）按 agent_id 进来的路径 | 两处 `hooks.apply("agent.visible", ...)` 仍在，且 `_require_agent` 的那处在 `if not agent: raise` 之前 |
| 108 | `api/services/agent/dsl_service.py` | import 区；`_require_agent` 取到 Agent 之后 | 追加 1 import + 1 处包装 | 数据分域：看不见的智能体也导不出 DSL | `hooks.apply("agent.visible", agent, session=self.session)` 仍在 `if agent is None: raise` 之前 |
| 92 | `dify-agent/src/dify_agent/layers/shell/layer.py` | prefix prompt 里那段依赖提示；`ShellLayer` 的字段与拼 prompt 处 | 抽成两份常量 + 各追加 2 条 + 1 处二选一 | 沙箱里生成中文 PDF：指到唯一一份 reportlab 能注册的 CJK 字体，并交代注册之后还要把它铺到每个样式 | 两个 prompt 里**各有一份**（probe 按常量分段匹配，只剩一份不算数——两份文本一样，整文件匹配会让活着的那份替死掉的那份作保）。**第二条不是第一条的补充说明**——reportlab 对内置单字节字体（`Code`/`Definition` 样式写死的 `Courier`、表格与 `canvas.setFont` 默认的 `Helvetica`）编不出的汉字既不报错也不告警，直接换成 ZapfDingbats 的实心方块画上去；只注册字体、不铺样式的报告长成「标题正常、正文整段方块」，看起来像字体没装。**上游只有一份写在 prefix prompt 里的依赖提示**，抽成 `_ONLINE_DEPENDENCY_PROMPT` / `_OFFLINE_DEPENDENCY_PROMPT` 两份、再由 `sandbox_offline_dependencies` 二选一的那一步也是我们的，所以那个字段与 `_OFFLINE_DEPENDENCY_PROMPT if … else _ONLINE_DEPENDENCY_PROMPT` 一并算在本条里；开关怎么传到这儿见 114–116 |
| 114 | `dify-agent/src/dify_agent/server/settings.py` | `ServerSettings` 字段区 | 追加 1 字段 | 把「这台沙箱的依赖是构建期预装的」做成 `DIFY_AGENT_SANDBOX_OFFLINE_DEPENDENCIES`，默认 false | `sandbox_offline_dependencies` 仍在。上游对它一无所知，读不到就是 False——**丢了不报错**，离线镜像继续拿到联网版提示 |
| 115 | `dify-agent/src/dify_agent/server/app.py` | `create_default_layer_providers(...)` 的构造实参 | 追加 1 行 | 把 114 读出来的值交给 layer providers | `sandbox_offline_dependencies=resolved_settings.sandbox_offline_dependencies` 仍在实参里 |
| 116 | `dify-agent/src/dify_agent/runtime/context.py` | `create_default_layer_providers` 形参与 `ShellLayer` 的构造实参 | 追加 2 处 | 把开关送到 shell 层 | 形参与透传**成对存在**：只剩形参，值就停在这一层，92 那个二选一永远走联网分支 |
| 123 | `dify-agent-runtime/docker/Dockerfile` | go-builder 阶段 `go mod download` 之前；python 阶段 `apt-get` 之前；`pip install uv` 之后 | 追加 4 行镜像源 + 一整段依赖烘焙 | 构建走国内源；并把 skill 脚本要用的 apt / Python / Node 依赖在构建期装进镜像，外加一个内置 wheelhouse | 两部分互不相干，**是两件事挤在一个文件里**：镜像源那 4 行（goproxy.cn / aliyun / tsinghua）是构建加速，按本仓库惯例本该待在一个 `.cn` 变体里——上游这个目录没有 `.cn` 配方，所以暂时直接写在这儿，合并时若与上游的源设置冲突，以上游为准再把这几行挪回来。烘焙那段看 `DIFY_AGENT_WHEELHOUSE`、`PIP_FIND_LINKS`、`UV_FIND_LINKS` 三个 ENV 仍在（断网时 `pip install --user` 靠它们命中本地包），以及 `COPY docker/extras /tmp/extras` 仍在；清单文件本身在企业命名空间里 |
| 124 | `dify-agent-runtime/README.md` | `## Help text generation` 之前 | 追加 1 节 | 123 的用法进文档 | `## Custom / offline dependencies` 一节仍在，且仍指向 `docker/extras/README.md` |
| 125 | `docker/envs/core-services/local-sandbox.env.example` | 文件末尾 | 追加 1 段注释 | 告诉部署方怎么把沙箱里的 pip / uv 摁在内网源上、或者干脆让它立刻失败而不是等外网超时 | 三段注释仍在。**全是注释、没有一个生效的赋值**——这一条改的是文档而不是默认行为，上游默认值一个都没动；其中 `SHELLCTL_LANDLOCK_RO_PATHS` 那一行尤其不能真的启用，它会覆盖上游的只读白名单 |
| 128 | `api/models/model.py` | `Message.retriever_resources` | 修改 | 兜住上游 Agent App 的残缺 `message_metadata`——任务被中断时 `_persist_message_usage` 只往里写 `usage` 一个键，`.get()` 随即返回 `None`，`MessageListItem` 校验不过，整条会话的 `/messages` 永久 400 | 该属性仍以 `or []` 结尾。**上游修的大概率就是这一行**，合并冲突时直接取上游版本，同时删掉 129 |
| 129 | `api/tests/unit_tests/models/test_app_models.py` | `TestMessageModel` 内、`test_message_to_dict_serialization` 之前 | 追加 1 个用例 | 钉住 128：`message_metadata` 只有 `usage` 时仍然给出 `[]` | `test_message_retriever_resources_when_metadata_lacks_key` 仍在；断言的是 `== []` 而不是 `is not None`——后者连 `{}` 之类的错误返回也能蒙混过去 |
| 117 | `docker/envs/core-services/dify-agent.env.example` | `DIFY_AGENT_E2B_SHELLCTL_PORT` 之后 | 追加 1 项 | 部署模板里给出这个开关 | `DIFY_AGENT_SANDBOX_OFFLINE_DEPENDENCIES=false` 仍在。**只有拆分 env 布局这一份**：`docker/.env.example` 里没有对应项，也不必补——离线部署用的是 `docker/envs/` 那一套 |
| 131 | `dify-agent/src/dify_agent/protocol/execution_binding.py` | `CreateExecutionBindingRequest` 之前与字段区末尾 | 新增 1 个模型 + 追加 1 字段 | 让建 Binding 的请求能带上 Managed Agents 的 Environment 声明（镜像与配额） | `SandboxSpec` 仍在，`CreateExecutionBindingRequest.sandbox_spec` 仍是 `None` 默认的可选字段。**默认必须是 None**：Managed Agents 之外的每一个调用方都不带这个字段，它们必须拿到和以前一样的行为。三个数值字段仍是 `gt=0`——容器运行时把 0 读成「不限制」，让 0 表达得出来等于给出一个没有内存上限的沙箱 |
| 132 | `dify-agent/src/dify_agent/protocol/__init__.py` | import 区与 `__all__` | 追加各 1 项 | 导出 131 的模型，API 侧才引得到 | 两处 `SandboxSpec` 仍在 |
| 133 | `dify-agent/src/dify_agent/runtime_backend/protocols.py` | `ExecutionBindingCreateSpec` 之前与字段区末尾 | 新增 1 个 dataclass + 追加 1 字段 | 后端中立契约这一层也要能带 | `SandboxContainerSpec` 与 `ExecutionBindingCreateSpec.sandbox_spec` 仍在。这一层**刻意不 import `dify_agent.protocol`**：它从来不依赖 wire DTO，两边镜像字段、由 134 转换 |
| 134 | `dify-agent/src/dify_agent/server/execution_bindings.py` | import 区、`ExecutionBindingServiceError` 之前、构造 `ExecutionBindingCreateSpec` 的实参 | 追加 2 import + 1 函数 + 1 行 | 把 wire DTO 转成后端契约 | `sandbox_spec=_container_spec(request.sandbox_spec)` 仍在；`_container_spec(None)` 仍返回 `None`——「没说」和「说了但什么都没要」在整条链路上必须一直是两回事 |
| 135 | `dify-agent/src/dify_agent/runtime_backend/enterprise.py` | import 区、`EnterpriseExecutionBindingBackend` 之前、`create_body` 组装处 | 追加 1 import + 1 函数 + 3 行 | 把 spec 发给网关 | `if gateway_spec:` 这个守卫仍在——**不能改成无条件写 `create_body["spec"]`**：网关那边有用例钉住「不带 spec 的 create 与以前逐字节一样」，无条件加键会直接把它弄红。`_gateway_spec` 仍只发调用方真正设了的字段 |
| 136 | `dify-agent/tests/local/dify_agent/protocol/test_working_environment.py` | `test_execution_binding_request_uses_opaque_backend_refs` 的期望字典 | 追加 1 项 | 131 加了字段，这个用例断言的是整份 `model_dump()` | `"sandbox_spec": None` 仍在期望里。对照用例在 `dify-agent/tests/local/dify_agent/runtime_backend/test_enterprise_sandbox_spec.py`（企业新增文件，不占台账） |
| 209 | `dify-agent/src/dify_agent/runtime/modules.py` | import 区与 `REGISTRY` 末尾 | 各追加 1 行 | 注册企业层 `staffos_limits`（`dify_agent/layers/staffos_limits/`）：单轮的模型请求数、工具调用数、Token、时长上限与重复调用守卫 | 两行仍在。**API 与 agent backend 必须一起升级**：API 在开关打开时会给每个运行请求带上这个层，未注册它的 agent backend 会拒绝整个请求；`tests/local/dify_agent/layers/staffos_limits/` 的 `test_registered_with_the_runtime` 钉住注册 |
| 142 | `web/app/components/base/markdown/streamdown-wrapper.tsx` | import 区（`./markdown-utils` 之后、`katex/dist/katex.min.css` 之前） | 追加 1 个 side-effect import | 智能体用 HTML 回答时，`<style>` 里那串 CSS 被当成正文段落显示出来（表格照常渲染，只有样式文本漏出来） | **上游文件只多了这一行，`buildRehypePlugins` 一个字都没改**——补丁靠 `web/staffos/markdown-sanitize` 往 streamdown 默认 schema 的 `strip` 数组上追加 `style` 生效，而本文件展开那份默认 schema 时是按引用复制 `strip` 的，所以拿到的是同一个数组（也因此与加载顺序无关）。丢掉这一行不报错，只是 CSS 又回到页面上，由 `web/staffos/__tests__/markdown-sanitize.spec.tsx` 钉住（它故意不 import 补丁本体，只 import 本文件）。**别把这个 import 挪到 `instrumentation-client.ts` 之类的全局入口**：那会把整个 streamdown 拽进每个页面的初始 bundle，正是上面「教训二」那一类。上游若自己把 `style` 加进 `strip`，本条与那个文件一起退役。**`markdown-with-directive/`（站内消息）不在覆盖范围内**：它先把字符串喂给 DOMPurify（`ALLOWED_TAGS: []`），而 DOMPurify 默认 `KEEP_CONTENT` 同样是丢标签留文本，等到 rehype 阶段已经没有元素可剥——同症状、异机制，要修得另找一处 |
| 143 | `api/controllers/mcp/mcp.py` | `post` 方法开头的 session 获取（原 `sessionmaker(...).begin()`，返回值由直接 return 改为先存后 commit） | 修改 | 修上游 bug：MCP 工具调用 advanced-chat/agent-chat 应用必挂 `InvalidRequestError: Can't operate on closed transaction inside context manager`——外层 `.begin()` 事务被 `_init_generate_records` 内部的 `session.commit()`（`message_based_app_generator.py:248`）关掉，之后任何 ORM 操作都触发 SQLAlchemy 的 `TransactionalContext._trans_ctx_check` 拒绝 | 改动形态见锚点列：普通 `Session` + `_process_mcp_message` 返回后 `session.commit()`（异常时 with 块 close 即回滚，与 `controllers/common/session.py` 的 `with_session` 语义一致）。这是上游 `app_import.py:92` 注释里那个坑的又一处（上游自己的规范：**服务内部会 commit 的调用方必须用普通 Session**），上游若自行修复，本条整体退役；`_retrieve_end_user` 里那处 `.begin()` 是独立短事务（只读），别顺手改掉 |

> 92、114–117、131–136 落在 `api/`、`web/` 之外，而 `scripts/staffos_verify.py` 的 `SCAN_ROOTS`
> 只有 api/web/docker/scripts——`dify-agent/` 整个子树 drift 与 diff 两个检查都够不到，
> 能发现它们被上游合并冲掉的只有各自的 probe。**114–117 在代码里也没有 `[staffos]` 标记**
> （92、131–136 有），所以 `grep -rn "\[staffos\]"` 找不全它们，以台账为准。
>
> 131–136 是一条五跳的链：Environment 的容器声明从 API 一路传到网关。**五跳每一跳都是可选的
> 追加，所以任何一跳被合并冲掉都是静默的**——Environment 照样校验通过、沙箱照样起得来，
> 只是悄悄用了部署的默认镜像而不是声明的那个。链路的另一端（网关收到之后怎么处理）由
> `staffos-sandbox-gateway/internal/gateway/spec_test.go` 钉住，那边整棵树是我们自己的。
>
> 92 与 114–117 是同一件事的两头（`138a9808b9`）：沙箱镜像可以把技能依赖在构建期预装进去，
> 装完之后上游那段「用 `uv run --with` 现装依赖」的提示就全是错的——那台沙箱不出网，
> 照着做只会失败重试，模型还会把失败当成暂时性错误换个镜像源再试一遍。
> 于是 92 把上游写在 prefix prompt 里的依赖提示抽成两份常量，shell 层按 114 传下来的开关二选一；
> 114–116 是这个开关从 `ServerSettings` 到 shell 层的三跳，117 是部署模板里的那一项。
> **链路上任何一环丢掉都不报错**：值读不到就是 False，离线镜像继续拿到联网版提示。
>
> 曾经有过 93–103 一组（`423f564d00`），把单个 run 的模型请求次数上限做成
> `DIFY_AGENT_RUN_REQUEST_LIMIT`（默认 500），为的是不吃 pydantic-ai `UsageLimits.request_limit`
> 的默认 50——工具用得密的任务撑不到时间上限就先撞满 50 次，整个 run failed，中间结果一起丢掉。
> **1.17.1 起上游自己在 `runner.py` 里写死了 `_MAX_AGENT_STEPS_PER_RUN = 500`**，
> 这 11 条注入点连同那个变量一起撤掉：部署里配的本来就是 500，行为没有变化。
> 代价是 `0`（不限）那个逃生口没有了，上游若哪天把 500 调回去，要做的是重新登记，不是复活变量。

> 89–91 是一组，接着 81–84 往下：那批把宿主自带的那几块**藏起来**，这一组管的是**别走出去**。
> 原门户通过给 iframe 赋 `src` 来切菜单：应用管理指向 `<base>/apps`，
> 智能体指向 `<base>/agents`。frame 内部的跳转它看不见——属性上还写着 `<base>/apps`，
> 文档却已经到了 `/`；此时再点应用管理，赋的是属性里已有的那个值，什么都不会重新加载，
> 于是用户停在总览页上，那两个菜单项都失灵。**真正的修法在宿主那边**（跟踪 frame 的实际位置，
> 或者由 frame 广播路由变化）；本仓库能独立生效的那一半，是让 frame 不要走出宿主打开的那一段。
> 所以面包屑那颗房子在嵌入态下改回本级列表页。总览没有因此丢失——它是宿主自己的「总览」菜单，
> 对应另一个 `src`，照常切得过去。
> 判定走 `useSyncExternalStore`（见 `web/staffos/breadcrumb-home.ts`）：答案取决于 `window.top`，
> 服务端没有，用 `useState` + `useEffect` 会撞上 `eslint-react/set-state-in-effect`，
> 直接在渲染期读则是一次 hydration 不一致。三个快照里服务端那个返回 `/`，与上游一致。
> 知识库、片段、部署三处详情页有同样的房子，**没有跟改**：宿主菜单里没有它们的入口，
> 嵌入态下根本到不了，改了只是白白多三个注入点。

> 17 与 80 是一组，拆的是同一个开关：**`ALLOW_REGISTER` 同时回答了两个问题。**
> 「陌生人能不能自助注册」和「刚被认证过的人能不能自动建号」，在公网部署上是一回事，
> 在企业网关面前不是——网关已经证明这人是员工，拿"陌生人不许注册"去拒绝他是答非所问。
> 于是门户用户由 `staffos.portal_access.provisioning` 用上游给首个管理员建号的那条调用
> （`is_setup=True`，不问注册许可、照样查座席）单独建号，80 把自助注册那三个端点单独关死。
> `ALLOW_REGISTER` 因此可以、也应该继续是 `false`。
>
> StaffOS Platform 集成替换了原门户的 OAuth2 登录。原来的 110（把原门户注册成上游 OAuth provider、
> 再给两个 gateway 套装饰器）随之整体退役，`ext_application_services.py` 回到上游原样。
> 新的登录不经过授权码交换，直接用浏览器带来的门户 `SESSION` 回网关核验，所以不再需要
> 上游 OAuth 流程的任何端口；登录页那颗按钮仍走上游前端的 OAuth2 SSO 路径（85、87 保留），
> 前端一行不改。

> 75–79 是一组，回答同一件事：**一个镜像怎么同时服务根部署和子路径部署。**
> Next.js 把 basePath 写死在构建产物里——routes-manifest、资源 URL、框架重定向的 Location——
> 运行时读不到；`fetch()` 的地址它也从不加前缀。于是构建期打占位符、启动时按 `.env` 填实，
> 两个 API 前缀跟着 basePath 一起打进去：75、76 管构建，77 管填实。
> 另一半在 Nginx——带前缀的请求原本谁都不匹配，掉进 `location /` 交给 web 容器，
> 换回一个 HTML 404 而不是 JSON：78、79 给它们补上带前缀的 location。
> 根部署下 `NGINX_BASE_PATH` 为空，78 的占位符渲染成空串，两侧都回到上游行为。

> **总开关（`ENTERPRISE_MODE`）**：每一项定制仍有自己的变量，但没有一项需要单独配置。
> 打开总开关，`web/staffos/enterprise-flags` 里那张表就给每一项发企业值；后端同名开关由
> `StaffOSEnterpriseModeConfig` 的两个 validator 填。这是为部署方便，不是为了少一个注入点——
> 台账没有因此变短。**代价是「未设置」不再等于「关闭」**：所以 5 里除总开关外的键都不能带
> `.default()`，13 里的覆盖不能带 `${X:-默认值}`，两处任何一个退回去，总开关都会静默失效
> （应用照常启动，只是每一项都读到自己那个默认值，与总开关无关）。
> 逐项覆盖仍然优先——显式写的值永远赢过总开关推导出来的值。

> 51–53、56 是一组，都在回答同一个问题：**前端能不能自己认出它是企业构建。**
> 3–4 让后端从 env 填 `SystemFeatures.branding`，前端全站据此换标识，这条路径没问题——
> 前提是 api 服务真的拿到了那几个值。可 branding 装的是**取值**（应用名、三个 Logo 地址），
> 总开关推不出取值，只能逐个写；于是「web 容器按企业版构建、api 服务没配 branding」这一种
> 组合会渲染成：企业皮肤、企业导航、企业文案，正中间一个 Dify Logo 加一行 LangGenius 版权。
> 51、56 与 52、53 就是把这两处交还给 web 容器自己回答：镜像里带着
> `web/public/staffos/logo-login.svg`，它就是这份构建的标识，不必等谁下发。
> **后端下发的仍然优先**——按租户换标识的部署照旧生效，兜底只在后端沉默时出现。
>
> 曾经有过一条 54，把登录后的落地页从主页改到应用中心：主页被移出导航（`SHOW_HOME_NAV`），
> 登录却仍落在那儿。72 让主页重新有了内容——企业总览——那条注入点连同 `web/staffos/post-login-landing`
> 一起撤掉了，上游的 `getClientLoginFallback()` 本来就返回 `/`。开关也跟着换了：
> `SHOW_HOME_NAV`（企业值 false）换成 `ENTERPRISE_HOME`（企业值 true），键数不变。
> 换而不是改值，是因为 `enterpriseFlag` 的语义是「企业值 / 上游值」二选一——沿用 `homeNav`
> 会让**非企业构建反而隐藏主页**，破坏「未配置即上游」。
>
> 55 与 46 同型：Notion 与三个爬虫（Firecrawl / Jina / WaterCrawl）都要出网，内网没有路由，
> 点开只能挂到超时——而且是新用户看到的第一屏。**已经用这两种源建好的知识库不受影响**：
> 追加文档时选择器根本不渲染，走的是 `dataset.data_source_type`。
>
> 57–58 接着 51–56 往下：51/56 换的是页面里画出来的标识，57/58 换的是**浏览器 chrome 读的**那一套
> ——标签页图标、PWA 安装图标、iOS 主屏图标。这批和前面那批不是一个机制：
> 上游把它们写死在 `layout.tsx` 的 `<head>` 里，服务端渲染，**浏览器在任何客户端代码跑起来之前
> 就把它们请求出去了**。上游确实有一个 `useDocumentTitle` 会在客户端换 favicon，但那时 Dify 的
> 图标已经取回来并显示过了，manifest 更是它完全没碰的。所以 57 必须在服务端解析。
>
> 素材由 `scripts/staffos/make_app_icons.mjs` 从徽标栅格化（192/512/maskable/apple-touch/
> 多尺寸 ICO + 一份 manifest）。输入是 `logo-mark.svg`——`make_login_logo.py` 顺带产出的**上色后**
> 徽标，不是原版 `logo.svg`：色表 `MARK_TINT` 只能有一处，抄进另一个脚本迟早会两边不一致。
> Windows 磁贴的两个 meta 直接不渲染，不做企业版：`browserconfig.xml` 里全是 Dify 图标，
> 而磁贴在任何在用的浏览器上都已经没有了。
>
> 45–50 是一组：45 让开关表的变量名在类型上可校验；46–47 从安装源里去掉 GitHub；
> 48 补齐上游 `AppIcon` 对 `link` 图标类型的渲染，49–50 靠它给新建的应用与智能体换默认头像。
> **48 不是新机制**：`icon_type` 的三个取值（`emoji`/`image`/`link`）都是后端本来就存的，
> `link` 的语义就是「`icon` 里放的是图片 URL」，agent roster 早就在读写它。上游只是没在
> `AppIcon` 里画它。素材放在 `web/public/staffos/`，存进库的是含 `basePath` 的可直接使用的
> URL——另外两处画 link 图标的地方（roster 卡片、智能体表单）都是把值直接交给 `<img src>`，
> 三处必须一致，否则同一条记录会因为谁来画而显示得不一样。

> 编号 8 已撤销：`useDocLinkEnabled` 原本加在 `web/context/i18n.ts`，但约 90 个上游测试
> 用 `vi.mock('@/context/i18n')` 整体替换该模块，新增导出在这些测试中会是 `undefined`。
> 现移至 `web/staffos/doc-links.ts`（企业命名空间，非上游文件，不计入冲突面）。
>
> 37–38 是一对，构成企业皮肤：37 把样式表接进构建，38 决定它是否生效。
> 皮肤同样默认关闭（`NEXT_PUBLIC_ENTERPRISE_SKIN`）——CSS 无法按 env 条件 import，
> 所以开关做在根元素属性上，样式表始终打包（约 9 KB），未开启时整段不匹配。
> 皮肤只有浅色一套，故 38 同时锁定 light 主题；上游的 dark.css 在开启时不再生效。
> 调色板由 `web/staffos/theme/generate-palette.ts` 从上游 light.css 生成，
> **合并上游后需重跑**，否则上游新增的颜色变量会在墨绿页面上露出 Dify 蓝。
> 字体自托管在 `web/staffos/theme/fonts/`，因为内网到 fonts.googleapis.com 没有路由。
> 放在 CSS 旁边而不是 `web/public/`，是因为 `@font-face` 的 `url()` 加不上 base path——
> 样式表里没有 JS。写死 `/staffos/fonts/...` 只在根部署下对，子路径部署直接 404 且无从得知。
> 用相对路径交给打包器发地址，两种部署都对。
> Noto Sans SC 是一份 100–900 可变字体，全字集 30 890 字、7.8 MB。
> **仓库里下发的 `noto-sans-sc.woff2` 是裁过的子集**：GB2312 的 6 763 字加拉丁标点，1.84 MB，
> 由 `web/staffos/theme/subset-font.py` 从 `fonts/source/` 里那份整份裁出来。
> 整份没有任何 CSS 引用，所以打包器不会 emit、镜像里也没有。
>
> 整份下发时占首屏传输量的 86%。`font-display: swap` 只保证它不挡**文字绘制**，
> 不会让它不占**连接**：控制台走的是明文 HTTP/1.1，浏览器对单个源只开 6 条连接，
> 这一个文件独占其中一条好几秒，排在后面的样式表和懒加载 chunk 只能干等。
> 两个线上现象就是这么来的——首屏画出没有样式的裸 HTML，以及 `ChunkLoadError`
> 被错误边界接住、显示「渲染此组件时发生了意外错误」。**两者刷新即好**，因为那时字体已在浏览器缓存里，
> 这也是它们长期被当成偶发灵异事件的原因。
>
> **代价是 GB2312 之外的字回退到系统字体**（繁体、生僻人名、CJK 扩展），
> 仍然渲染，但句子中间字形会变。`--font-sans` 里 `'Noto Sans SC'` 后面那串兜底
> （PingFang SC / 微软雅黑）因此是有用的，别当装饰删掉。
>
> 试过按 `unicode-range` 切片的做法：一个字都不丢，中文首屏还能再小一半，但要往仓库里放
> 7–32 个二进制加一套生成/校验机器。**为这点收益不值得**，何况第一版还把分片建立在
> `i18n/zh-Hans` 的实际用字上，等于把字体文件绑死在译文上，改句文案就要重排全部产物。
> 现在的做法只有一个文件、一条命令。`subset-font.py` 用 `recalcTimestamp=False` 钉住
> `head.modified`，否则 fontTools 每次都写当前时间，重跑即便没改也是一堆二进制 diff。
>
> 35–36 是一对：35 换菜单结构，36 换菜单文案的类型出口。35 默认不生效
> （`NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV` 未设置时按引用原样返回上游数组），
> 所以上游 `main-nav/__tests__/index.spec.tsx` 那 1400 行断言不需要改动——
> 这是刻意的：改了它，往后每次合并都要在测试里解冲突。
> （73 后来在该文件开头加了一个 `beforeAll`，仍然一行断言都没碰。）
> 36 是一次性接缝，后续任何企业新增文案都走 `web/staffos/i18n-overlay/resources.ts`，不再新增注入点。
>
> 39 与 35 是一对：35 把「集成」拆成两个一级菜单后，二级栏里就有两行在重复用户刚点过的入口，
> 于是 39 在这两条路径上把它整个撤掉，工具的四类改用页头上方的标签条。
> 两者共用 `NEXT_PUBLIC_SPLIT_INTEGRATIONS_NAV`，不另设开关——二级栏是否多余取决于一级菜单长什么样。
> **`data-source`/`trigger`/`agent-strategy`/`extension`/`custom-endpoint` 仍保留二级栏**：
> 主导航不列它们，标签条也到不了，撤掉后这几页会一个导航都没有。
> 承接二级栏职责的 `web/staffos/integrations-chrome.tsx` 直接复用了上游的
> `IntegrationSidebarActions` / `IntegrationSidebarUtilityActions`（见「上游依赖」的含义，
> 但这两个是同一 fork 内的前端符号，不进那张表），只在外面套了宽度与方向的盒子——
> 给上游组件加 `orientation` 属性会多出一个注入点，而差别只是宽和方向。
>
> 43–44 是品牌方案（3–4）的副作用修复，不是裁剪。44 是本 fork 唯一一处为企业行为改上游测试的地方
>（47 是新增用例，72–73 是与企业层无关的计时修复）——
> 只动 fixture、不动断言，因为那四个用例断言的行为一个字都没变，变的只是它们没写出来的前提。
> 上游只在 ENTERPRISE 分支里打开 `branding.enabled`，
> 因此把它当成"当前是企业版"来用；本 fork 为了避开 `DEPLOYMENT_EDITION=ENTERPRISE` 带来的
> 闭源远程调用，改从 env 打开它，两者就此脱钩。受影响的只有这一处——其余 20 处
> `branding.enabled` 用法都真的只关心品牌。**日后若再有上游代码拿 `branding.enabled` 当版本判据，
> 症状都是这一种：调到 `only_edition_enterprise` 的接口拿 404。**
>
> 42 隐藏的是**工作空间切换卡**：社区版一个实例只有一个工作空间，也没有新建入口，
> 这张卡点开就是一条记录，名字还是后端按注册者拼的。上游把「工作空间设置」和「邀请成员」
> 也挂在这个弹层里，但同一个设置弹窗从 账户 → 偏好设置 也能打开（含成员页），因此不补入口。
> 多工作空间部署必须把 `SHOW_WORKSPACE_SWITCHER` 留成默认的 true，否则没有办法切换。
>
> 注：9–12、18、20–34、40–41、59–71 为 UI 条件渲染/注册，合并冲突时以上游结构为准重新包裹即可，不影响功能正确性。
> 但 18 有个额外约束：上游 `slash.spec.tsx` 断言了注册顺序，重新包裹时不能改动顺序；
> 33 与 40 各有一个布局约束（见表内），31 与 40 的守卫写在组件体内而非调用处，
> 重新包裹时别退化成逐个调用点包。
> 3–4 是品牌方案的核心，冲突时必须人工确认执行顺序。
> 14–15 是扩展层的两个总开关，任何一个丢失都会让整层静默失效——应用照常启动，只是不再是企业形态。
>
> **教训**：向上游被广泛 mock 的模块新增导出会静默破坏测试。企业逻辑一律放企业命名空间，
> 只有必须修改上游既有值时（如 `defaultDocBaseUrl`）才动上游文件。
>
> **教训二（35 踩过）**：企业模块被上游模块 import 时，它自己的 import 也会进上游的模块图。
> `staffos/main-nav-routes` 起初 `import { env } from '@/env'`，把 zod 与整份 env schema
> 拽到了 `MainNav` 背后——上游导航测试从 10s 变 50s，懒加载的 web-apps 区块超过
> `findByRole` 的 1s 超时，测挂了一个本不该受影响的用例。现改为直读
> `process.env` / `document.body.dataset`（与 `@/env` 同源，仅跳过 zod 校验）。
> **凡是会被上游模块 import 的企业模块，都要盯住它引入了多重的依赖。**

| 1.18-1 | `web/app/components/goto-anything/actions/commands/discord.tsx` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-2 | `web/service/base.ts` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-3 | `web/features/studio-list-navigation/__tests__/index.spec.tsx` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-4 | `dify-agent/src/dify_agent/runtime_backend/__init__.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-5 | `dify-agent/tests/local/dify_agent/runtime_backend/test_enterprise_sandbox_spec.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-6 | `dify-agent/tests/local/dify_agent/layers/shell/test_layer.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-7 | `api/migrations/versions/2026_09_15_1000-a1e7c4d90b21_staffos_managed_agents.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-8 | `api/migrations/versions/2026_09_16_1000-b4c2d80f1a37_staffos_managed_environments.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-9 | `api/migrations/versions/2026_09_16_1400-c7f1a93e5d82_staffos_managed_tokens.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-10 | `api/migrations/versions/2026_09_16_1800-d5a8e21c6b94_staffos_managed_triggers_webhooks.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-11 | `api/migrations/versions/2026_10_19_1200-e3b7c41d9a25_staffos_portal_access_agent_grants.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-12 | `api/migrations/versions/2026_10_20_1000-4d61eae94930_staffos_portal_access_resource_grants.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-13 | `api/migrations/versions/2026_10_22_1000-7c2e9a4b1d63_staffos_resource_migration.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-14 | `api/migrations/versions/2026_10_22_1400-3f8d2b6c9a17_staffos_migration_origin.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-15 | `api/migrations/versions/2026_10_24_1000-8a4f1c7d2e93_staffos_webapp_access.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-16 | `api/migrations/versions/2026_10_24_1400-c5e2a9d04b71_staffos_audit_log.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-17 | `api/migrations/versions/2026_10_24_1800-d7b3f1a9c264_staffos_end_user_identities.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-18 | `api/migrations/versions/2026_10_30_1000-8b4e1f2a6c35_staffos_ops_hourly_stats.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-19 | `api/migrations/versions/2026_10_30_1600-3c9d5e7a1b42_staffos_ops_alerts_and_models.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 1.18-20 | `api/migrations/versions/2026_10_30_1700-f1e8a0c3d926_merge_dify_118_enterprise.py` | 1.18.0 合并适配 | 保留或迁移 | 企业功能与新版接口兼容 | 由对应回归测试及合并记录验证 |
| 188 | `api/migrations/versions/2026_10_31_1500-b7d41e9c2a58_staffos_skill_market_installs.py` | 新文件，接在 `f1e8a0c3d926` 之后 | 新增 1 个迁移 | 技能市场的安装记录表 `staffos_skill_market_installs`（模型 `api/staffos/skill_market/models.py`） | 合并上游后 `flask db heads` 必须只有一个头；上游新增迁移时写一个合并迁移把两个头接起来，不要改本文件的 `down_revision` |
| 194 | `api/migrations/versions/2026_11_07_1200-e8c3a7f15b20_staffos_agent_traces.py` | 新文件，接在 `b7d41e9c2a58` 之后 | 新增 1 个迁移 | 本地 Agent 轨迹表 `staffos_agent_traces`（模型 `api/staffos/traces/models.py`） | 同 188：合并上游后 `flask db heads` 必须只有一个头，上游新增迁移时写合并迁移，不要改本文件的 `down_revision` |
| 212 | `api/migrations/versions/2026_12_08_1200-d4a91c7e3b52_staffos_agent_quality.py` | 新文件，接在 `c20a1200a001` 之后 | 新增 1 个迁移 | 智能体质量的三张表：`staffos_agent_eval_cases`、`staffos_agent_eval_run_groups`、`staffos_agent_limits`（模型 `api/staffos/quality/models.py`） | 同 188：合并上游后 `flask db heads` 必须只有一个头，上游新增迁移时写合并迁移，不要改本文件的 `down_revision` |

## 企业命名空间（不计入冲突面）

上游永不写入这些路径，因此改动不需要登记，`scripts/staffos_verify.py` 也据此把它们从漂移检查中排除。

| 路径 | 内容 |
|------|------|
| `api/staffos/` | StaffOS 后端能力，包括 hook 注册、数据分域、StaffOS Platform 网关客户端、门户守卫与资源授权 |
| `api/configs/staffos/` | 企业配置类 |
| `api/controllers/staffos/` | 企业蓝图，前缀 `STAFFOS_API_URL_PREFIX`（默认 `/staffos/api`） |
| `api/controllers/staffos_sso/` | StaffOS Platform 登录端点，沿用前端约定的 `/console/api/enterprise/sso` 路径 |
| `api/tests/unit_tests/staffos/` | 企业层单元测试 |
| `api/extensions/ext_staffos.py` | 扩展层入口，受 `STAFFOS_EXTENSION_ENABLED` 控制，默认关闭 |
| `web/staffos/` | 企业前端：文档/公网站点/插件调试入口策略、i18n overlay |
| `web/public/staffos/` | 企业品牌素材：`logo-login.svg`（横版含字标，导航栏与登录页都用它）、`logo.svg`（纯徽标，横版图的生成输入）、`favicon.ico`、`app-icon-workflow.svg` 与 `agent-icon-robot.svg`（新建应用/智能体的默认头像，见 49–50）；`fonts/` 下是皮肤自托管的 Noto Sans SC 与 IBM Plex Mono |
| `docker/envs/staffos.env.example` | 企业环境变量基线 |
| `docker/.env.staffos` | 企业生产环境（离线部署）的整份 `.env`，用法见文件头 |
| `docker/nginx/basepath.conf.template` | 子路径部署的 Nginx location 片段，`NGINX_BASE_PATH` 非空时才渲染（见 79） |
| `docker/nginx/conf.d/00-staffos-gzip.conf` | 响应压缩。上游 `nginx.conf.template` 里 `#gzip on;` 是注释掉的，但它的 http 块结尾就是 `include /etc/nginx/conf.d/*.conf;`，gzip 又是 http 级指令，compose 还整目录挂了 `conf.d`——所以新增一个文件就够，上游模板一个字不用动，也就没有会被合并弄坏的注入点。收益主要在 API 的 JSON（web 容器的 Next.js 自带 `compress: true`，出来时已压过）。`gzip_types` 是白名单且**刻意不含 `text/event-stream`**：压了流式对话会一顿一顿地吐字 |
| `web/docker/stamp-basepath.js` | 启动时把 basePath 占位符替换成实值的脚本（见 77） |
| `api/Dockerfile.cn`、`web/Dockerfile.cn` | 镜像源变体，上游不发这两个文件名 |
| `api/Dockerfile.cn.dockerignore`、`web/Dockerfile.cn.dockerignore` | 上面两个的构建上下文。BuildKit 按 dockerfile 名字挑忽略文件，没有 include 也没法互相引用，所以只能是同名兄弟文件的逐字副本；`staffos_verify` 的 mirrors 检查盯着它们不许走散 |
| `docker/docker-compose.yaml` | 自动生成（`generate_docker_compose` 产物），不手动编辑 |
| `docs/staffos/` | 全部定制文档，索引见该目录 `README.md` |
| `scripts/staffos_verify.py` | 本台账的校验脚本 |
| `scripts/staffos/` | 企业构建脚本（品牌素材生成等），不参与运行时 |
| `dify-agent/Dockerfile.cn` | agent-backend 镜像的国内构建配方；上游只有 `Dockerfile`，不写 `.cn` |
| `dify-agent/src/dify_agent/layers/staffos_limits/`、`dify-agent/tests/local/dify_agent/layers/staffos_limits/` | 运行限制层及其测试（注册见 209） |
| `.npmrc` | pnpm 的 Node 二进制镜像源，见文件内注释 |

> ⚠️ **`.npmrc` 与表中其它路径不同：上游拥有过它。**
> 上游的 `.npmrc` 只有一行 `save-exact=true`，在 afbc30c9ed「chore: update to pnpm 11」里删掉了。
> 我们这份内容与它毫不相干（`node-mirror:release`），列在此表只是让漂移检查不把它当成未登记改动。
> 上游若重新引入这个文件，合并会冲突，两边内容并存即可。

## 上游依赖（不是改动，但同样会在升级时断）

企业层从上游 import 了一批符号。这些**不算注入点**——没改上游一个字，既没有 `[staffos]` 标记，
也不会出现在 diff 里，所以台账、漂移、diff 三道检查全都看不见它们。
但上游一旦改名或把函数挪进类里，应用会在启动时 ImportError。
`scripts/staffos_verify.py` 的 deps 检查用 AST 解析上游模块的顶层名字，把这类失败提前到合并时。
**光能 import 还不够**：上游改个参数名、少一个参数、多一个必填参数，导入照样成功、应用照样启动，
直到用户点下那个按钮才 TypeError。所以 deps 同时比对每个调用点的实参与上游签名——
认不出的关键字、过多的位置参数、上游新增的必填参数，都在这里报出来。

| 上游文件 | 被谁依赖 | 符号 |
|---------|---------|------|
| `api/controllers/console/auth/oauth.py` | `api/controllers/staffos_sso/oauth2.py` | `_redirect_with_console_session`、`_safe_console_redirect_target` |
| `api/repositories/account_oauth_repository.py` | `api/controllers/staffos_sso/oauth2.py` | `AccountServiceOAuthSessionGateway` |
| `api/repositories/account_integration_repository.py` | `api/staffos/portal_access/provisioning.py` | `SQLAlchemyAccountIntegrationRepository`（复用已有 StaffOS 账号绑定，保留原门户绑定记录，两个身份源的同号账号保持隔离）|
| `api/services/account_service.py` | `api/staffos/portal_access/provisioning.py` | `AccountService`、`TenantService` |
| `api/core/db/session_factory.py` | `api/staffos/portal_access/provisioning.py` | `get_session_maker` |
| `api/core/db/session_factory.py` | `api/staffos/portal_access/local_admin.py` | `get_session_maker`（本地管理员判定：未绑定StaffOS Platform用户、且是某个工作区 owner/admin） |
| `api/controllers/common/rbac/checks.py` | `api/staffos/portal_access/guard.py` | `RBAC_CHECKS_ATTR`、`RBACCheck`（守卫读上游自己挂在路由上的场景标注，不维护路由清单；属性改名会让守卫一个场景都读不到）|
| `api/libs/token.py` | `api/staffos/portal_access/guard.py` | `build_force_logout_cookie_headers` |
| `api/libs/login.py` | `api/staffos/portal_access/guard.py` | `current_account_with_tenant_optional` |
| `api/services/rbac/members.py` | `api/staffos/portal_access/filters.py` | `ResourcePermissionKeys`、`ResourcePermissionSnapshot`、`MyPermissionsResponse` |
| `api/controllers/common/session.py` | `api/controllers/staffos/portal_access_api.py` | `with_session` |
| `api/extensions/ext_blueprints.py` | `api/extensions/ext_staffos.py` | `_apply_cors_once`、`AUTHENTICATED_HEADERS`、`EXPOSED_HEADERS` |
| `api/libs/login.py` | `api/staffos/scoping/visibility.py` | `current_account_with_tenant_optional` |
| `api/libs/token.py` | `api/staffos/portal_access/webapp.py` | `extract_webapp_passport`（发布页的 passport 从 Cookie 或 `X-App-Passport` 取，取法跟着上游走）|
| `api/libs/passport.py` | `api/staffos/portal_access/webapp.py` | `PassportService`（验 passport 并取出其中的 `app_id`，与请求头里的应用码一起把关）|
| `api/constants/__init__.py` | `api/staffos/portal_access/webapp.py` | `HEADER_NAME_APP_CODE` |
| `api/controllers/console/auth/login.py` | `api/staffos/audit/recorder.py` | `LoginApi`、`LogoutApi`、`RefreshTokenApi`（审计按视图类的模块路径认出密码登录与退出，按路由 `/console/api/refresh-token` 跳过令牌刷新；挪位置或改名会让登录记成普通请求、刷新刷满日志）|
| `api/libs/helper.py` | `api/staffos/audit/recorder.py` | `extract_remote_ip` |
| `api/core/db/session_factory.py` | `api/staffos/audit/recorder.py`、`query.py` | `get_session_maker`（审计写入用独立会话，不搭请求自己的事务）|
| `api/libs/login.py` | `api/staffos/audit/recorder.py` | `current_account_with_tenant_optional` |
| `api/models/model.py` | `api/staffos/invocations/query.py`、`portal_users.py` | `App`、`EndUser`、`Message`（调用日志直接读上游的运行表；读到的列——`invoke_from`、`from_source`、`workflow_run_id`、`provider_response_latency`、`message_tokens`/`answer_tokens`、`status`、`error`——是属性，改名过得了这里的检查、过不了 `tests/unit_tests/staffos/invocations/`）|
| `api/models/workflow.py` | `api/staffos/invocations/query.py` | `WorkflowRun`、`WorkflowAppLog`（`type`、`triggered_from`、`created_from` 的取值决定来源归一，见 `docs/staffos/invocation-log.md`）|
| `api/models/agent.py` | `api/staffos/invocations/query.py` | `Agent`（托管智能体轮次的应用名）|
| `api/core/db/session_factory.py` | `api/staffos/invocations/query.py`、`portal_users.py` | `get_session_maker`（导出流式读用独立会话；记门户用户不搭发布页请求的事务）|
| `api/enterprise/telemetry/exporter.py` | `api/staffos/telemetry_export.py` | `is_enterprise_telemetry_enabled`、`EnterpriseExporter`（前者被整个替换：上游若把版本判断挪到别处，外送会**静默**停掉而不报错）|
| `api/extensions/ext_enterprise_telemetry.py` | `api/staffos/telemetry_export.py` | `is_enabled`、`get_enterprise_exporter`、`_exporter`（替换判断、补建导出器单例）|
| `api/tasks/enterprise_telemetry_task.py` | `api/staffos/telemetry_export.py` | `process_enterprise_telemetry`（登记进 Celery 并改投 `ops_trace` 队列）|
| `api/services/tracing/service.py` | `api/staffos/traces/lookup.py` | `ApplicationTracingService`、`ApplicationTracingService._resolve_status_source`（从日志里的一条消息、一次工作流运行或一个节点执行找到它的轨迹，与上游状态接口同一个函数；它是私有方法，上游改名或改成别的拆法时这里先报）|
| `api/repositories/application_trace_repository.py` | `api/staffos/traces/lookup.py`、`api/controllers/staffos/agent_traces_api.py` | `ApplicationTraceRepository`、`TraceCollectionError` |
| `api/models/application_trace.py` | `api/staffos/traces/collection.py`、`store.py`、`lookup.py` | `ApplicationTraceRun`、`ApplicationTraceBatch`（`store.py` 读它的 `run_id`、`spans` 取回系统提示词；读到的列——`provider`、`capture_agent`、`capture_content`、`state`、`error_code`——是属性，改名过得了这里的检查、过不了 `tests/unit_tests/staffos/traces/`）|
| `api/core/ops/unified_trace/entities.py` | `api/staffos/traces/store.py` | `CanonicalSpan`、`CanonicalSpanKind`、`CanonicalSpanStatus`、`CanonicalTrace`（本地表存的就是这棵树；Token 只数 LLM span，依赖上游归一化把 Agent/链路 span 上的汇总挪进 `aggregate_*`）|
| `api/models/model.py` | `api/staffos/traces/collection.py` | `App`、`AppMode`（哪些应用的运行把终态排进队列：工作流与对话流，上游的终态给它们组装整棵树）|
| `web/app/components/workflow/run/external-trace-row.tsx` | `web/staffos/agent-trace/api.ts` | `ExternalTraceSource`（类型；上游三种来源换成本地查法，上游加了第四种时 `tsc` 在 `localTraceTarget` 的 `switch` 上报错）|
| `api/core/ops/exceptions.py` | `api/staffos/traces/collection.py` | `RetryableTraceDispatchError`（本地写失败时借上游的退避重试）|
| `api/core/db/session_factory.py` | `api/staffos/traces/collection.py`、`lookup.py` | `get_session_maker` |
| `api/extensions/ext_application_services.py` | `api/controllers/staffos/agent_traces_api.py` | `application_services`（`agent_tracing_configs.resolve_app_id` 把智能体 id 换成它的应用）|
| `api/services/app/agent_app_contracts.py` | `api/controllers/staffos/agent_traces_api.py` | `AgentAppNotFoundError` |

复用而不是复制，是有意的取舍：门户用户的建号走上游 `create_account` / `create_tenant_member`，
上游后续加在这条路上的座席数限制会自动继承；智能体场景直接读上游路由上的 `rbac_checks`，
上游新加的智能体路由不用在这里登记就会被守卫覆盖。代价就是上面这张表。

## 临时热修（有退役条件）

本节和上面两张表的性质不同：这里的东西**不该长期存在**。每条都是为了在无法立刻升级
上游的窗口期内维持功能，且上游已经有了对应修复——所以每条都必须写清退役条件，并由
某种机制在条件满足时**主动报错**，而不是指望有人记得。

**本节当前为空。**

> 1.17.1 合并时退役了唯一一条：`dify-agent/staffos/patch_sandbox_upload_path.py`。
> 它修的是 1.16.1 沙箱下载把未展开的 `~/` 路径交给 `dify-agent file upload`，CLI 只做
> `filepath.Abs()`，拼出 `<workspace_cwd>/~/...` 并报 `local file not found`——Console 侧
> 表现为文件树能浏览、下载 500。上游修复是 `a048f35099`(#39480) + `916d7e1c96`(#40143)，
> 都在 1.17.0；被补的 `sandbox_files.py` 在 1.17.0 已被 `binding_files.py` 取代而不复存在，
> 正是登记时写下的退役条件。按那条条件执行：删掉 `dify-agent/staffos/` 整个目录与
> `dify-agent/Dockerfile.cn` 里的 `COPY`/`RUN` 两行。同一批症状里的 `no_active_session`
> （会话结束后历史产物下不下来）也随基线升级一并解决——1.17.0 起沙箱由持久化的
> Agent Workspace Binding 定位，不再依赖 `agent_runtime_sessions` 里的 ACTIVE 行。
>
> 留作范例的是当时的做法：直接改 `sandbox_files.py` 一行更短，但那个文件在 1.17.0 已被删除，
> 合并时会撞上 modify/delete 冲突；改成构建期补丁后，git 里变化的只有企业自有路径，
> **冲突面为零**，退役信号由「补丁脚本找不到目标文件 → 镜像构建失败」提供——
> 比一次 rebase 冲突更难被忽略。下一条临时热修照此办理。

## 尚未登记（后续阶段）

- **业务 hook 挂点**：在关键 service 上调用 `staffos.hooks.emit/apply`（阶段四）。
  每加一处都要登记；这是台账最容易失控的地方，应优先考虑能否用已有开关解决。

> ⚠️ **`/console/api/enterprise/sso/*` 是借来的路径。**
> 这段路径由 Dify 企业版占用，我们借用它的前端契约换来前端零改动
> （`web/service/sso.ts`、`web/app/signin/components/sso-auth.tsx` 一个字都没改）。
> **若将来采购 Dify 企业版，这里会正面冲突**——届时两边会往同一路径注册蓝图。
> 应对方式是改 `controllers/staffos_sso/__init__.py` 里的 `url_prefix` 并改用自有登录按钮，
> 属于企业命名空间内的改动，不增加冲突面。

## 合并后核对

```bash
python scripts/staffos_verify.py
```

脚本做五件事：核对台账登记的每个锚点仍然存在；核对上表中每个上游符号仍可 import、且调用签名仍然对得上；
核对每对必须逐字一致的镜像文件没有走散；确认没有未登记的 `[staffos]` 改动；
带 `--base` 时，比对出的每个差异文件都必须落在台账或企业命名空间内。

```bash
python scripts/staffos_verify.py --base vendor/1.x
```

`--base` 是最强的一道检查——它连没打标记的改动也能抓到。上游合并完成后应当以这条为准。
