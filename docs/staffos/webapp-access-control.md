# 应用发布页（WebApp）访问控制

上游的应用发布页（`/chat/<code>`、`/workflow/<code>` 这些分享链接）**拿到链接谁都能用**：
Dify 企业版靠一个闭源的访问服务把关，社区版没有这个服务，`/api/passport` 给每个访客发一张
匿名通行证，之后再也不问是谁。对企业部署来说，一条被转发出去的链接就等于一个对外开放的入口，
既漏数据，也白白消耗模型额度。

StaffOS Platform打开后，浏览器访问发布页时本来就带着门户的 `SESSION` Cookie，所以把关的依据现成就有。
本功能用它给发布页加一道门。

## 规则

每个应用由能管理它访问权限的人（创建者/维护者、工作空间管理员；智能体还要求StaffOS Platform角色带
`agentstudio:agent:grant`）在三种模式里选一种：

| 模式 | 谁能用 | 说明 |
|---|---|---|
| 任何人 | 拿到链接的任何人，不用登录 | 上游原来的行为。嵌在外部站点里的发布页拿不到门户 Cookie，只能选这一项 |
| 门户登录用户 | 登录了门户的任何人 | **没设置过的应用默认是这一项** |
| 指定人员与组织 | 名单上的人员和组织，**加上**本来就能在控制台看到这个应用的人 | 后者指：创建者/维护者、工作空间管理员、在「访问权限」里被授予该应用（或其智能体）任一级别的人 |

- 名单里的组织默认**含下级组织**——「给平台部开」几乎总是指整个部门。名单与控制台授权共用同一套
  选人组件，只能选到自己在StaffOS Platform里看得见的人和组织。
- 切换模式不会清空名单：名单只在「指定人员与组织」下生效，切回来还在。
- 上游变量 `WEBAPP_PUBLIC_ACCESS_ENABLED=false` 时不提供「任何人」；已经设成「任何人」的应用
  按「门户登录用户」处理。

**每次请求都按门户会话现查**，不是只在拿通行证时查一次。通行证本身不代表人，所以不是它放行：
门户退出、账号停用或人员调岗后，最长 60 秒（身份缓存的 TTL）发布页随之失效。开关打开以前发出去的
匿名通行证（上游的通行证不过期）也因此不再管用。

## 用户看到什么

- **没登录门户**：发布页跳到它自己的登录页，页面显示「请先登录门户」和一颗「重新打开应用」。
  在门户登录后点它，回到应用。
- **登录了但不在名单上**：显示「你没有使用此应用的权限，请联系应用负责人开通。」
- **网关连不上**：接口返回 503，页面提示加载失败；不会因为网关故障而放行。

管理入口：应用、智能体列表卡片的「访问权限」对话框，授权列表下方的「发布页访问」一节。
只有开关生效时才出现。

## 开关

`STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED`，留空跟随 `ENTERPRISE_MODE`。**只在
`STAFFOS_PLATFORM_ENABLED=true` 时生效**——身份来自StaffOS Platform，没有它就无从判断。是否生效看两处：
api 启动日志里的 `staffos web app access control enabled`，以及
`GET /console/api/staffos/portal-access/status` 返回的 `webapp_access_control`。

**升级须知。** 已经打开StaffOS Platform的部署，升级后所有没设置过的应用都变成「门户登录用户」：

- 嵌在外部站点、或给门户外的人用的发布页，要由负责人改成「任何人」，或者先把开关写成 `false`
  再逐个设置；
- 每个应用一行设置，没有批量入口。需要大面积放开时，可以直接写表
  `staffos_webapp_access_settings`（`access_mode` 取 `public` / `organization` / `specific`）。

## 实现

- **在哪拦**：上游 `web` 蓝图的 `before_request`（`api/staffos/portal_access/webapp.py`），上游文件
  一行不改。下列路由不拦：`/system-features`、`/webapp/access-mode`、`/webapp/permission`、上游
  企业版的 web 登录系列（`/login`、`/logout`、`/email-code-login*`、`/forgot-password*`，社区版里用不上），
  以及人工介入表单（`/form/human_input/*`、`/human-input-forms/files`，它们自带一次性令牌）。
- **认哪个应用**：请求头 `X-App-Code` 和请求带的通行证**都看**，每个都要放行。上游的路由信通行证、
  发通行证的接口信请求头，只看一边就能拿 A 应用的通行证配 B 应用的代码绕过去。
- **返回码**：用上游企业版的 `web_sso_auth_required` 和 `web_app_access_denied`（都是 401）。上游
  发布页前端本来就会处理它们：前者跳到 `/webapp-signin`，后者把消息显示出来。
- **`/login/status` 特殊处理**：发布页第一个就问它，而且把它的报错当成致命错误（一直转圈）。上游会凭
  旧通行证回答「已登录」，登录页随即又把人送回应用、再被拦下来，形成死循环。所以不放行时这里不报错，
  而是回答「未登录」，让应用的下一个请求拿到真实结果。
- **登录页提示**：`web/app/(shareLayout)/webapp-signin/page.tsx` 一处注入（台账 180）。上游在企业版
  web 登录关闭时显示「web 登录已禁用」，StaffOS Platform + 本开关下改为门户提示
  （`web/staffos/portal-access/webapp-signin-notice.tsx`）。是否生效向StaffOS Platform状态接口查询（`webapp-portal-gate.ts`），**不带
  Cookie**：带着控制台会话却没有门户会话的请求会被控制台守卫登出，打开发布页不该有这种副作用。
- **数据**：模式存 `staffos_webapp_access_settings`（每个应用至多一行，没有行即默认）；名单存
  `staffos_resource_grants`，资源类型 `webapp`、级别 `use`，与控制台授权共用「人员 / 组织 / 含下级」的
  匹配逻辑，但不是 `ResourceType`，控制台的授权列表、资源授权页、按人员查都碰不到这些行。
  每次保存写一条 `staffos_resource_grant_audits`，事件 `webapp_access.replaced`，记前后的模式与名单。
- **接口**：`GET/PUT /console/api/staffos/portal-access/<apps|agents>/<id>/webapp-access`，
  请求体 `{access_mode, subjects, version}`；`version` 与控制台授权一样防覆盖，过期返回 412。

## 不覆盖的面

| 面 | 现状 |
|---|---|
| 服务 API（`/v1`） | 靠 API 密钥，不经过发布页 |
| MCP 服务 | 靠 MCP 服务地址里的令牌 |
| 探索 / 已安装应用 | 在控制台里，已经要求控制台登录（且StaffOS Platform下要求门户会话） |
| 人工介入表单 | 自带一次性令牌，发给指定的人 |
| 文件签名链接 | 见 [platform-hardening.md](platform-hardening.md) 第四节 |
| 同一浏览器换人 | 发布页的会话（`EndUser`）跟着浏览器走，不跟门户账号。A 退出门户、B 在同一浏览器登录后打开同一个应用，看得到 A 的对话历史——与上游公开发布页的行为相同，公共电脑上要提醒用户关闭浏览器 |

## 代码位置

| 位置 | 作用 |
|---|---|
| `api/staffos/portal_access/webapp.py` | 规则、`before_request`、管理接口的读写 |
| `api/staffos/portal_access/models.py` | `WebAppAccessMode`、`WebAppAccessSetting` |
| `api/migrations/versions/2026_10_24_1000-8a4f1c7d2e93_staffos_webapp_access.py` | 建表 |
| `api/controllers/staffos/portal_access_api.py` | `webapp-access` 接口；状态接口的 `webapp_access_control` |
| `api/extensions/ext_staffos.py` | `_register_webapp_access_control` |
| `web/staffos/portal-access/webapp-access.tsx` | 「访问权限」对话框里的「发布页访问」 |
| `web/staffos/portal-access/webapp-portal-gate.ts`、`webapp-signin-notice.tsx` | 发布页登录页：是否生效的判定、门户提示 |
| `web/app/(shareLayout)/webapp-signin/page.tsx` | 上游登录页的一处注入（台账 180） |
| `api/tests/unit_tests/staffos/portal_access/test_webapp.py`、`web/staffos/__tests__/portal-access-webapp-access.spec.tsx` | 测试 |
