# 平台加固：插件、验签、日志留存、文件链接

上游的默认值是给「成员彼此信任的小团队」定的。企业部署里每个门户用户都以 editor 身份入组，
同样的默认值就变成了风险：谁都能装插件、插件包不验签、对话原文永久保存、文件链接 7 天内谁拿到都能下。

本文是这四项的处理方式。除插件权限外都是上游自带的变量，只改部署模板 `docker/.env.staffos`，
不碰代码。

| 项 | 上游默认 | 本部署 | 承载方式 |
|---|---|---|---|
| 插件安装 / 调试权限 | 工作区没保存过设置时**所有成员**可装、可调试 | 安装只限 owner/admin，调试谁都不行 | `STAFFOS_PLUGIN_PERMISSION_HARDENED`，随总开关 |
| 插件包签名校验 | 开（`FORCE_VERIFYING_SIGNATURE=true`） | 曾被关掉，现恢复为开；内部插件用企业密钥签名 | 上游变量 |
| 对话与运行日志 | 永久保存 | 保留 180 天 | 上游变量 |
| 文件签名链接有效期 | 300 秒 | 曾放宽到 7 天，现收紧到 1 天 | 上游变量 |

**升级的部署要手工改 `.env`。** `install.staffos.sh` 在升级时不改写已有的 `.env`，所以老部署
拿不到模板里的新取值。安装脚本的「配置一览」会列出这三项上游变量的当前值，未到位时给出黄色提示；
照着 `.env.staffos` 的同名项改完、重启对应服务即可。

## 一、插件安装权限

**问题。** 插件权限存在 `account_plugin_permissions` 表里，每个工作区一行。工作区从没保存过设置时，
上游的 `plugin_permission_required` 直接放行所有人（源码注释原话 "no permission set, allow access
for everyone"）。StaffOS Platform用户一律以 editor 入组，于是任何能登录的人都能上传 `.difypkg`，
让 plugin_daemon 以完整权限执行里面的 Python。远程调试同理：拿到调试密钥就能把本机代码挂进平台。

**处理。** 开关打开后，工作区第一次访问插件接口（`/console/api/workspaces/current/plugin/` 下的
任意路由，包括设置页读权限的那个）时，写入一行「安装：仅管理员 / 调试：任何人都不行」。

- 这是一条普通的工作区设置。管理员在「插件 → 权限设置」里改成别的值，以后不会被覆盖。
- 已经保存过插件权限的工作区不会被改，不管当初是谁保存的。
- 关掉开关不会撤回已经写入的设置——它们已经是这个部署的配置了。
- 「管理员」指工作区的 owner/admin。StaffOS Platform角色带 `agentstudio:workspace:admin` 的人以 admin 入组，
  本地管理员本来就是 owner/admin。

**为什么不改上游的装饰器。** 装饰器守护的全部路由、以及设置页读取当前权限的那个接口，都在
`/workspaces/current/plugin/` 之下。在这个前缀上挂一个 `before_request`，就能保证行在第一次判定之前
已经存在——这正是需要的全部保证。上游的装饰器、设置接口和它们的测试都原样不动，台账不增加条目。

**开关**：`STAFFOS_PLUGIN_PERMISSION_HARDENED`，留空跟随 `ENTERPRISE_MODE`。它和数据分域不同，
不会让任何人看不见原有的东西，只是安装按钮对非管理员消失，所以可以随总开关打开。

**排查。**

- 「成员说插件页没有安装按钮」：预期。让管理员装，或管理员在权限设置里放开。
- 「写了开关没生效」：看 api 启动日志里有没有 `staffos plugin permissions hardened`；
  第一次访问插件页后会有一条 `workspace ... had none, set installs to admins`。
- 「想确认某个工作区的当前值」：`select * from account_plugin_permissions where tenant_id = '...';`

## 二、插件包签名校验

**问题。** 部署模板曾把 `FORCE_VERIFYING_SIGNATURE` 改成 `false`（`be08fa52c0`），为的是能装没有签名的包。
代价是任何 `.difypkg` 都能装进平台。

**处理。** 恢复为 `true`：Dify 官方签名的包（含离线下载的 Marketplace 包）照常安装，
没有签名或签名对不上的包一律拒绝。只影响此后的安装，已经装好的插件不受影响。

自研或内部插件改用**企业自己的密钥**签名，而不是关掉校验。plugin_daemon 0.6.10 支持第三方公钥校验：

```bash
# 1. 生成密钥对（只做一次；私钥离线保管，泄露就等于谁都能签）
dify signature generate -f staffos_plugin

# 2. 给插件包签名，得到 my_plugin.signed.difypkg，安装的是这个文件
dify signature sign my_plugin.difypkg -p staffos_plugin.private.pem

# 3. 自查
dify signature verify my_plugin.signed.difypkg -p staffos_plugin.public.pem
```

然后把公钥放到 `docker/volumes/plugin_daemon/public_keys/`（容器内是 `/app/storage/public_keys/`），在 `.env` 里写：

```
THIRD_PARTY_SIGNATURE_VERIFICATION_ENABLED=true
THIRD_PARTY_SIGNATURE_VERIFICATION_PUBLIC_KEYS=/app/storage/public_keys/staffos_plugin.public.pem
```

多个公钥用英文逗号分隔。改完 `docker compose up -d --force-recreate plugin_daemon`。

`dify` 命令来自 dify-plugin-daemon 发布的插件开发 CLI（不是本仓库的 `cli/`），离线环境需要单独带过去。
这两个变量没有写进 compose 的 `environment` 段：plugin_daemon 的 `env_file` 本来就包含 `./.env`，
写在 `.env` 里就能到容器。

## 三、对话与运行日志留存

**问题。** 上游默认永久保存每一条对话、每一次工作流运行的输入输出原文。对话里常有用户粘贴进来的
业务数据和个人信息，存得越久泄露面越大。

**处理。** 打开上游自带的两个清理任务，都按 180 天：

| 变量 | 清理什么 | 触发时间 |
|---|---|---|
| `WORKFLOW_LOG_CLEANUP_ENABLED=true`、`WORKFLOW_LOG_RETENTION_DAYS=180` | `workflow_runs` 及节点执行记录、触发日志，以及它们关联的 Chatflow 消息 | 每天 02:00 |
| `ENABLE_CLEAN_MESSAGES=true`、`SANDBOX_EXPIRED_RECORDS_RETENTION_DAYS=180` | `messages` 及反馈、文件、引用、Agent 思考过程 | 每天 04:00 |

180 天对齐《网络安全法》对网络日志「不少于六个月」的留存要求，更短的值要先确认合规口径。
变量名里的 `SANDBOX` 是上游的历史命名：云版只清理免费（sandbox）套餐租户，自部署版清理全部消息，
本部署走的是后者。

两项都由 `worker_beat` 触发，在 worker 默认就消费的 `retention` 队列上执行。
改完重启 `worker` 与 `worker_beat`；打开当天不会立刻删除。

操作审计日志有自己的留存设置（`STAFFOS_AUDIT_LOG_RETENTION_DAYS`，默认 180、不得更短），
见 [audit-log.md](audit-log.md)。

⚠️ **从日志页做的标注会随原消息一起删除。** 在「日志与标注」里对某条回答点「改进回复」，
生成的标注挂在那条消息上（`message_annotations.message_id`），消息过期时上游连同标注一起删。
需要长期保留的标注请在「标注」页直接新建，或定期导出。

Agent 运行记录另有 `DIFY_AGENT_RUN_RETENTION_SECONDS`（模板里是 3 天），与这两项无关。

## 四、文件签名链接有效期

**问题。** 文件签名 URL 本身不带登录鉴权，拿到链接的任何人在有效期内都能下载。
模板曾放宽到 7 天（`02e68296ec`），原因是 Agent 产物在任务执行途中就签名，任务跑完再点就过期了。

**处理。** 收紧到 1 天（`FILES_ACCESS_TIMEOUT=86400`）：覆盖「下午发起、第二天上午来取」的过夜任务，
外泄窗口缩短到原来的七分之一。

代价：链接是写进回答正文的，打开历史对话时不会重新签名，所以超过 1 天的历史产物链接会失效，
需要重新运行或到文件区下载。任务都在一小时内结束的部署可以再收紧到 `3600`。

## 代码位置

| 位置 | 作用 |
|---|---|
| `api/staffos/hardening/plugin_permission.py` | 插件权限的企业默认值与 `before_request` |
| `api/configs/staffos/StaffOSGovernanceConfig` | `STAFFOS_PLUGIN_PERMISSION_HARDENED` |
| `api/extensions/ext_staffos.py` | `_register_plugin_permission_hardening` |
| `docker/.env.staffos` | 其余三项的取值与说明 |
| `docker/install.staffos.sh` | 「配置一览」里的加固项与未到位提示 |
| `api/tests/unit_tests/staffos/hardening/` | 单元测试 |
