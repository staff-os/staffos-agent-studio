# 数据分域：谁看得见哪些智能体

上游把工作区当成一个小组：同一个 workspace 里的成员彼此完全可见，谁都能打开谁的编排、
日志和 API 密钥。企业部署里 workspace 是「一个单位」，这条默认就不合适了——
所有人的智能体挤在同一份列表里，权限无从谈起。

本项定制在租户之下再切一刀：**管理员看全部，其余人只看自己的。**

## 开关

```
STAFFOS_DATA_SCOPING_ENABLED=true
```

**默认关闭，且不随 `ENTERPRISE_MODE` 打开**——这是唯一一个要单独写下来的 staffos 开关。
其余定制改的是外观和登录入口，这一项改的是「谁能看见什么」：靠总开关隐含打开的话，
一次升级就会让半个工作区的应用从各自的列表里消失，现象像数据丢了而不像策略生效，
而这正是从现象最难倒推回原因的一类故障。

它也不嵌在 `STAFFOS_EXTENSION_ENABLED` 里面：写了这一行就生效，不需要同时打开扩展层，
否则会出现「配置写了、重启了、什么也没发生」。判定函数每次调用都重新读这个开关，
所以即便 handler 因为某次 import 副作用被注册上，关着的部署行为仍与上游完全一致。

## 规则

| 角色 | 看得见什么 |
|------|-----------|
| `owner`、`admin` | 整个工作区，不受任何限制 |
| `editor`、`normal`、`dataset_operator` | 自己 `created_by` 的，以及自己是 `maintainer` 的 |

管理员不受限是刻意的：应用交接、离职接管、审计都要有人能看到全部，
`maintainer` 这个字段本来就是上游为交接准备的。

同时认 `created_by` 与 `maintainer` 也是为了交接——只认创建人的话，
原作者一离职，接手的人就看不见自己正在维护的应用了。

智能体（`agents` 表）的归属看两处：自己创建的，或者**管辖它的应用**归自己。
对花名册智能体，管辖它的就是它自己那个 Agent App；对工作流内联智能体，
是它所在的那个工作流应用（与上游 `peek_authz_app_id` 的口径一致）。

## 收紧了哪些面

- **列表**：工作区应用、智能体列表、最近打开、收藏 —— 四个面共用
  `AppService._build_app_list_filters`，一处收窄全部生效。
- **直链**：`/console/api/apps/<app_id>/**` 全部子资源（编排、日志、标注、API 密钥、
  统计、DSL 导出……）。别人的应用读成「不存在」，返回的是上游自己的 404，
  不是 403 —— 不告诉调用者「这个 id 存在但不给你看」。
- **智能体路由**：`/console/api/agent/<agent_id>/**` 同理。
- **花名册与工作流邀请选择器**：编排里挂智能体节点时，只能挑自己的智能体。
- **企业首页**：概览里的「应用创建」「智能体创建」「发布」活动与待标注待办，
  都只显示自己那份。

## 刻意没有收紧的面

这些不是遗漏，是产品决定：

- **知识库、工具、模型凭证**：跨人复用的共享资产。收紧它们会让别人的智能体挂不上
  你的知识库，问题比解决的多。
- **服务 API（`/v1`）与已发布的 webapp**：那是终端用户在用，本来就不在控制台的
  可见性语义里。判定拿不到控制台账号时一律放行。
- **后台任务（Celery）与内部 API**：同上。在那里 fail-closed 只会让任务凭空失败。
- **探索页的试用/推荐应用**：跨租户的模板，走的是另一个加载器
  （`get_app_model_with_trial`），收紧它会让模板集体 404。
- **工作流运行时已有的智能体引用**：节点执行走
  `core/workflow/nodes/agent_v2/binding_resolver.py`，不经过这里的守卫。
  也就是说，分域之前已经引用了同事智能体的工作流**仍然跑得通**，
  只是编排界面上挑不到、点不进去。

## 已知残留

- `POST /console/api/workflows/online-users` 接受调用者传来的 app_id 列表，
  只按租户过滤。构造请求可以探到别人应用上有谁在线（拿不到应用内容）。
- 应用/智能体重名校验是全工作区的：可能出现「这个名字我看不到、但说已被占用」。

## 代码位置

| 位置 | 作用 |
|------|------|
| `api/staffos/scoping/visibility.py` | 全部判定逻辑：谁受限、归属条件、四个 hook 处理器 |
| `api/staffos/hooks.py` | 上游调用的 hook 注册表 |
| `api/extensions/ext_staffos.py` | 注册入口（`_register_data_scoping`），独立于扩展层开关 |
| `api/configs/staffos/StaffOSDataScopingConfig` | 开关本身，以及它为什么不跟随总开关 |
| 台账 104–108 条 | 上游五个文件里的注入点与合并后的验证方式 |

四个 hook：`app.list_filters`（列表过滤条件）、`app.visible`（应用直链）、
`agent.list_stmt`（花名册语句）、`agent.visible`（智能体直链）。
`hooks.apply` 在没有处理器注册时原样返回入参，所以上游那几行在社区模式下是零成本的。

## 排查

- **「我的列表空了」**：先确认角色。`normal` 角色本来就不能创建应用，
  分域之后自然一个也看不到——这是预期，不是 bug。
- **「同事的智能体点不进去」**：预期。让管理员操作，或把 `maintainer` 转给他。
- **「写了开关没生效」**：容器里 `env | grep STAFFOS_DATA_SCOPING` 确认变量真的进去了
  （拆分 env 布局写 `docker/envs/staffos.env`，单文件布局写 `docker/.env`），
  再看 api 启动日志有没有 `staffos data scoping enabled` 那一行。
- **「关了还是被限制」**：`scoped_account_id()` 每次调用都读
  `dify_config.STAFFOS_DATA_SCOPING_ENABLED`，读到 false 一律返回 `None`；
  `/staffos/api/health` 会列出当前注册的 hook，可以据此确认。
