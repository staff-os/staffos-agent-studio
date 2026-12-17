# 操作审计日志

上游社区版没有审计日志：谁改了哪个应用的工作流、谁删了知识库、谁在什么时候从哪台机器登录过、
谁连续输错了密码，事后都无从查起。Dify 企业版把这件事放在闭源的管理后台里，社区版没有对应能力。
对等保和内部审计来说，这是硬缺口。

本功能在 api 里加一个旁路记录器，把这些事写进一张只追加的表，工作空间管理员在控制台
「审计日志」页查询、筛选、导出。

## 记什么、不记什么

| 类别 | 记录 | 说明 |
|---|---|---|
| 控制台变更 | 控制台蓝图（上游 `console` 与企业的 `staffos_console`、`staffos_portal_access`）上的每一个 POST / PUT / PATCH / DELETE | **成功和失败都记**：被拒绝的修改同样是记录的一部分 |
| 批量读取 | 路由里含 `export` / `download` 的 GET | 导出 DSL、下载迁移包、导出审计日志本身 |
| 密码登录与退出 | 上游 `LoginApi` / `LogoutApi` | 登录失败也记，并记下**尝试的邮箱**——失败的登录除此之外什么都不知道。成功登录按邮箱找到账号记为操作人；账号没加入任何工作空间时上游回 200 + `result: fail`，这里记为登录失败（`reason: no_workspace`）。退出在上游清掉会话之前先记下是谁 |
| StaffOS Platform登录 | `/console/api/enterprise/sso/...` 回调 | 成功记门户用户编号与姓名；失败记失败原因码 |
| 发布页访问被拦截 | StaffOS Platform + 发布页访问控制下，「指定人员与组织」把人挡在门外时 | 记门户用户与应用，见 [webapp-access-control.md](webapp-access-control.md) |

刻意不记的：

- **普通浏览**（列表、详情的 GET）。全记会把变更淹没在翻页里；「谁看了什么」是访问控制的问题，
  不是这张表的。
- **令牌刷新**（`/console/api/refresh-token`）。每个打开的标签页都按定时器发，没有审计价值。
- **请求体**。工作流草稿、提示词、知识库内容里可能有业务数据和个人信息，写进审计表等于多一份拷贝。
  只记路径参数（`app_id` 之类）和登录邮箱，**从不记密码**。
- **重复保存**。工作流编辑器边打字边自动保存草稿，同一个人对同一对象的同一个成功修改，60 秒内只记
  第一条（`REPEAT_WINDOW_SECONDS`，靠 Redis `SET NX EX` 去重）。**删除、失败、登录类事件从不合并**——
  连续十次登录失败恰恰是要看的东西。Redis 不可用时一律照记：多几行，不缺记录。

每一行包括：时间（UTC 存储，页面按浏览器时区显示）、事件类型、控制台账号（编号、姓名、邮箱）、门户用户
（编号、姓名）、方法、路由模板、实际路径、资源类型与编号（取路径里第一个 `*_id`）、状态码、来源 IP、
User-Agent、补充信息（JSON）。

来源 IP 沿用上游 `extract_remote_ip` 的取法：先 `CF-Connecting-IP`，再 `X-Forwarded-For` 的**第一个**
地址，都没有才用直连地址。上游 nginx 对 `X-Forwarded-For` 是追加而不是覆盖，客户端自己带上的值会排在
最前面——所以这一列在没有前置代理改写这个头的部署里**只能作参考，不能作为取证依据**。

## 谁能看

工作空间所有者与管理员。页面与接口各判一次，普通成员只看到「仅对管理员开放」。

能看到的范围是本工作空间的记录，**加上**不属于任何工作空间的记录——登录失败时还不知道是谁，
自然也不知道属于哪个空间。本部署所有人都在同一个工作空间里，实际上就是全部记录。

日志只读：没有编辑、没有删除接口，唯一会删行的是下面的留存清理。

## 开关与留存

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAFFOS_AUDIT_LOG_ENABLED` | 留空＝跟随 `ENTERPRISE_MODE` | 关闭时不注册记录钩子、不排清理任务；页面显示「当前部署未开启审计日志」 |
| `STAFFOS_AUDIT_LOG_RETENTION_DAYS` | `180` | `0`＝永久保留；其余值**不得小于 180**，配置校验直接拒绝启动 |

180 天的下限对齐《网络安全法》对网络日志「不少于六个月」的留存要求，与
[platform-hardening.md](platform-hardening.md) 里对话与运行日志的留存取同一口径。
清理由 `worker_beat` 每天 04:30 触发，在 worker 默认就消费的 `retention` 队列上按 5000 行一批删除，
不会长时间锁表。

关闭开关不会删除已有记录；重新打开后接着写。

## 页面

控制台左侧导航「接入」分组下的「审计日志」（`/audit-logs`），只在 `ENTERPRISE_MODE` 构建里出现、
只给管理员显示。

- 筛选：关键字（匹配控制台姓名/邮箱、门户姓名、路径，或精确匹配门户用户编号）、事件类型、结果（成功
  ＝状态码 < 400）、起止日期（按浏览器时区的整天，含结束当天）。点「查询」才生效。
- 导出：按当前筛选导出 CSV，最多 50,000 行，带 BOM，Excel 直接打开中文不乱码。导出本身也会被记一笔。

## 接口

挂在企业控制台蓝图上（`/console/api/staffos/...`），都只接受管理员：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/audit-logs?page=&limit=&keyword=&event=&outcome=&since=&until=` | 分页列表，`limit` 最大 100；`since`/`until` 为 ISO 8601 时刻，`until` 不含 |
| GET | `/audit-logs/export?...` | 同样的筛选，流式 CSV |

开关关闭时两者都回 404 `audit_log_disabled`；筛选参数不合法回 400 `invalid_filters`。

## 实现

- **一个 `after_request` 钩子**挂在应用上（不是某个蓝图上），因为StaffOS Platform登录在 `staffos_sso` 蓝图、
  发布页拦截在上游 `web` 蓝图，都不在控制台蓝图里。钩子先用请求本身判断要不要记；代码里知道更多
  信息的地方（StaffOS Platform登录、发布页拦截）用 `audit.note(...)` 在 `g` 上留一条说明，钩子据此记录，
  不论方法和蓝图。
- **写入用独立会话**，不搭请求自己的事务：业务回滚了，「有人试过」这件事照样留下。写入失败只打日志，
  **绝不影响请求本身的响应**。
- **不改上游一个文件**。依赖的上游符号（`LoginApi`、`LogoutApi`、`RefreshTokenApi`、
  `extract_remote_ip`、`current_account_with_tenant_optional`、`get_session_maker`）登记在
  [injection-points.md](injection-points.md) 的「上游依赖」表，`scripts/staffos_verify.py` 在合并时检查。
- 表 `staffos_audit_logs`（迁移 `c5e2a9d04b71`），按 `(tenant_id, created_at)`、
  `(actor_account_id, created_at)`、`created_at` 建索引。没有 `updated_at`：行写下后不再变。

## 已知限制

- **不记读操作**，所以回答不了「谁看过这个应用」。
- **服务端 API（`/v1`）与发布页的正常使用不记**。前者有应用自己的调用日志，后者有对话日志；这里只记
  被拦截的那部分。跨应用的运行汇总见 [invocation-log.md](invocation-log.md)。
- 门户退出、会话过期这类发生在门户侧的事，本平台看不到。
- 上游若把密码登录挪到别的视图类，登录会被记成普通的「控制台操作」而不是「登录」——
  `staffos_verify.py` 的依赖检查会在合并时报出来。

## 代码位置

| 位置 | 内容 |
|---|---|
| `api/staffos/audit/recorder.py` | 记什么、何时记：钩子、`note`、去重 |
| `api/staffos/audit/query.py` | 筛选、分页、CSV 导出 |
| `api/staffos/audit/tasks.py` | 留存清理任务 |
| `api/staffos/audit/models.py` | 表结构与事件常量 |
| `api/controllers/staffos/audit_api.py` | 控制台接口 |
| `api/extensions/ext_staffos.py` | `_register_audit_log`：注册钩子与清理计划 |
| `web/staffos/audit/` | 页面、接口客户端、导航可见性 |
| `web/app/(commonLayout)/audit-logs/page.tsx` | 路由（台账 181） |
| `api/tests/unit_tests/staffos/audit/`、`web/staffos/__tests__/audit-log.spec.tsx` | 测试 |
