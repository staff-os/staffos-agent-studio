# 外呼与外部内容审计

内网部署下，"哪些代码会主动往公网发包"和"哪些界面元素会指向打不开的地方"是两个必须逐条查实的问题。
本文记录审计结论与依据，**每一条都标注了源码位置**，升级后可以照着重查。

审计基线：本仓库当前 `main`。方法是从"无人操作时会发生什么"倒推，
而不是把所有出现过的域名列一遍——测试夹具里的域名不构成风险。

## 一、会主动外呼的三处

这三处**不配置就会真的发包**，和"留空即不加载"的第三方 SDK 不是一类。

### 1. 社区遥测 —— 默认开启 ⚠️

最重要的一条。判定条件在 [`api/extensions/ext_celery.py`](../../api/extensions/ext_celery.py)：

```python
if (
    dify_config.DEPLOYMENT_EDITION == DeploymentEdition.COMMUNITY
    and not dify_config.DISABLE_TELEMETRY
    and not dify_config.DO_NOT_TRACK
    and not dify_config.CI
):
```

三个默认值合起来就是"开"：`DEPLOYMENT_EDITION` 默认 `COMMUNITY`
（`api/configs/deploy/__init__.py`），`DISABLE_TELEMETRY` 与 `DO_NOT_TRACK` 均默认 `False`
（`api/configs/feature/__init__.py`）。也就是说**标准自部署默认就在上报**。

- 端点：`https://otel.dify.ai/v1/events`，失败回落 `https://otel.dify.cn/v1/events`
- 频率：安装时一次 + 每日心跳（celery beat）
- 内容（`CommunityTelemetryService._build_payload`）：`instance_id`(UUID)、版本、edition、
  `deployment_type`、schema 版本、操作系统、CPU 架构、时间戳
- 不含业务数据。但内网环境下，"每天有一个包出去"本身就是要向安全部门解释的事

**处置**：`DISABLE_TELEMETRY=true` + `DO_NOT_TRACK=true`。两项都写——单靠一项，
上游哪天调整默认值就会静默恢复。

### 2. 版本更新检查

[`api/controllers/console/system.py`](../../api/controllers/console/system.py) 的 `/version`
接口会 `httpx.get(CHECK_UPDATE_URL)`，默认 `https://updates.dify.ai`。

但它有个前置条件：前端只在 `!systemFeatures.brandingEnabled` 时才调这个接口
（`web/app/(commonLayout)/external-service-sync.tsx`）。**开启企业 branding 后前端不会调**。

**处置**：`CHECK_UPDATE_URL=` 留空，接口会在发请求前直接返回本地版本。属纵深防御——
挡的是 difyctl、脚本等其他调用方。

### 3. Marketplace / Creators Platform

`marketplace.dify.ai`、`creators.dify.ai`。这两个上下游门控都齐全：
后端 `MARKETPLACE_ENABLED` 在 `plugin_service`、`dependencies_analysis`、`plugin_migration`、
`rag_pipeline` 等 8 处判断，并决定是否注册 `check_upgradable_plugin` 定时任务；
前端读 `systemFeatures.enable_marketplace` 决定是否渲染入口。

**处置**：基线已有 `MARKETPLACE_ENABLED=false`、`CREATORS_PLATFORM_FEATURES_ENABLED=false`，
无需额外工作。

## 二、只在配了 key 才加载的第三方组件

这一类默认就是关的，列出来是为了"显式写空"，避免有人从别处抄配置时带进来。

| 组件 | 门控 | 会加载什么 |
|------|------|-----------|
| Amplitude | `AMPLITUDE_API_KEY` 非空（`web/app/components/base/amplitude/init.ts` 首行即 `if (!AMPLITUDE_API_KEY) return`） | 行为分析 + session replay |
| Zendesk | `ZENDESK_WIDGET_KEY` 非空（`web/app/components/base/zendesk/index.tsx`） | `static.zdassets.com/ekr/snippet.js` |
| Sentry | `SENTRY_DSN` | 错误上报 |
| CookieYes / Turnstile | 各自 site key | Cookie 同意条 / 人机校验 |

**处置**：基线中全部显式留空。

## 三、指向公网的界面入口

不外呼，但会给用户一个点不开的按钮——对内网部署来说等同于故障。

| 入口 | 位置 | 处置 |
|------|------|------|
| 帮助菜单（含 GitHub、Release Notes、License） | `web/app/components/main-nav/index.tsx` | `SHOW_DOC_LINKS=false` 整体隐藏（注入点 9） |
| 论坛 / Discord | `main-nav/components/support-menu.tsx` | 挂在帮助菜单内，随之隐藏 |
| 文档链接 ×161 | 全站 | `DOC_BASE_URL` 改向内部文档站 |
| 命令面板 `/docs`、`/forum`、`/community` | `goto-anything/actions/commands/slash-provider.tsx` | `SHOW_DOC_LINKS` / `SHOW_COMMUNITY_LINKS`（注入点 18） |
| 主页模板区"查看更多" → `marketplace.dify.ai/templates` | `explore/app-list/explore-app-list-header.tsx` | **本次新增**：`SHOW_COMMUNITY_LINKS`（注入点 20） |
| Web app"自定义前端" → clone GitHub 模板 + 部署到 Vercel | `agent-detail/access/components/web-app-access-card.tsx` | **本次新增**：`SHOW_COMMUNITY_LINKS`（注入点 28） |
| Agent 配置/访问点/日志/监控的"了解更多"、"API Reference" | `features/agent-v2/agent-detail/**` | **本次新增**：`SHOW_DOC_LINKS`（注入点 26/27/29–34） |
| 集成各分区（模型供应商、工具、数据来源、触发器、Agent 策略、扩展、自定义端点）的"了解更多" | `integrations/page.tsx` 的 `DescriptionWithLearnMore` | **本次新增**：`SHOW_DOC_LINKS`，一处守卫盖住全部分区（注入点 21） |
| 插件远程调试入口及其"查看文档" | `integrations/sidebar-actions.tsx`、`plugins/plugin-page/debug-info.tsx` | **本次新增**：`SHOW_PLUGIN_DEBUG_ENTRY` / `SHOW_DOC_LINKS`（注入点 22/23） |

命令面板是**独立于帮助菜单的第二个入口**——`Ctrl+K` 输入 `/forum` 照样能打开 forum.dify.ai。
容易漏，因为它不在任何可见的菜单里。

"自定义前端"按当前策略走 `SHOW_COMMUNITY_LINKS` 而不是 `SHOW_DOC_LINKS`：它不是文档，
弹层里是"从 GitHub clone 模板 → 部署到 Vercel"的完整引导，两个目的地都没有内网对应物。

插件调试入口是这批里唯一不是链接的一项，因此给了独立开关：它暴露的是本实例的
调试 host/port/key，隐藏它的理由是不该交给最终用户，与链接可不可达无关。

处理方式是**不注册**而不是注册后隐藏：注册表的模糊搜索
（`registry.ts` 的 `fuzzySearchCommands`）会扫全部已注册命令，隐藏结果拦不住它。

## 四、已知但暂不处理

- **`https://assets.dify.ai/images/File%20Upload.svg`** —— 数据源图标的硬编码兜底，
  出现在 `api/core/datasource/entities/datasource_entities.py` 与 `api/core/plugin/impl/datasource.py`。
  没有开关，改它要动上游代码。影响仅限于一个图标加载失败（显示为空），不阻塞功能。
  若要处理，正确做法是在企业层加一条 hook 改写图标地址，而不是改上游常量。
- **`https://dify.ai/schemas/...`** —— JSON Schema 的 `$id`，是标识符不是要去下载的地址
  （`core/schemas/registry.py`），不会产生请求。
- **插件仓库 issue 链接**（`github.com/langgenius/dify-plugins/issues/new`）——
  出现在插件页与工作流节点选择器。关掉 marketplace 后这些页面本身多数已不可达，
  剩余的属于"点了打不开"，优先级低于上面几项。

## 五、复查方法

升级后重跑这几条即可，不必重做整个审计：

```bash
# 遥测判定条件是否还是那四个
grep -n "DISABLE_TELEMETRY" -A 4 api/extensions/ext_celery.py

# 是否出现了新的默认指向 dify.ai 的配置项
grep -rn "default=.*dify\.ai" api/configs/

# 前端是否新增了硬编码的社区/文档入口
grep -rn "discord.gg\|forum.dify.ai\|docs.dify.ai\|marketplace.dify.ai" --include=*.tsx web/app web/features | grep -v __tests__

# 文档入口是否又出现在没有守卫的组件里
grep -rln "useDocLink()" --include=*.tsx web/features/agent-v2 web/app/components/integrations
```

第三条一定会有大量命中（文档链接本来就有 161 处），看的是**有没有出现在新的组件里**。
