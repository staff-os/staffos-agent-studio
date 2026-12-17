# Dify 企业二次开发方案

## ⚠️ 法律合规提醒

Dify 采用 **修改版 Apache 2.0 许可证**（见 `LICENSE` 文件），其中明确规定：

> **LOGO and copyright information**: 在使用 Dify 前端的过程中，不得移除或修改 Dify 控制台或应用程序中的 LOGO 或版权信息。

移除 LOGO 和版权信息需要获得商业授权。请在进行品牌替换前，确认贵企业已获取相应的商业许可，或咨询法律团队确认合规性。

---

## 一、架构总览

采用 **Extension + Core** 双层架构，所有企业定制内容统一收纳在 `enterprise/` 目录中。

```
┌─────────────────────────────────────────────────────────┐
│  Extension Layer (enterprise/)                          │
│  品牌资源、环境变量、补丁、脚本、Hook、Feature Flag      │
├─────────────────────────────────────────────────────────┤
│  Core Layer (api/, web/, docker/)                       │
│  Dify 上游代码（尽量不修改，仅通过配置和 Hook 扩展）       │
└─────────────────────────────────────────────────────────┘
```

### 目录结构

```
dify/
├── api/                            # Dify 后端（上游代码）
│   ├── controllers/enterprise/     # ★ 企业 API 控制器（Flask Blueprint）
│   ├── enterprise/hooks.py         # ★ 后端 Hook 扩展系统（可导入位置）
│   ├── configs/feature/            # 已修改: 新增 BrandingConfig
│   └── services/feature_service.py # 已修改: 支持社区版 branding
├── web/                            # Dify 前端（上游代码）
│   ├── env.ts                      # 已修改: 新增 NEXT_PUBLIC_APP_NAME
│   ├── config/index.ts             # 已修改: 新增 APP_NAME 常量
│   ├── app/layout.tsx              # 已修改: meta 标签品牌化
│   ├── hooks/use-document-title.ts # 已修改: 标题品牌化
│   └── ...
├── enterprise/                     # ★ 企业统一扩展层
│   ├── branding/                   # 品牌资源 + 品牌配置
│   │   ├── assets/                 #   logo、favicon 等图片资源
│   │   ├── config.ts               #   品牌配置（名称、公司、Footer 等）
│   │   └── README.md
│   ├── config/                     # 运维配置
│   │   ├── custom.env              #   定制环境变量
│   │   ├── patches/                #   代码补丁文件
│   │   └── scripts/                #   自动化脚本（6 个）
│   ├── auth/                       # 企业认证扩展
│   ├── hooks/                      # Hook 系统（前端 + 后端文档）
│   │   ├── use-enterprise.ts       #   前端 Hook 扩展点
│   │   └── README.md
│   ├── plugins/                    # 企业插件
│   ├── middleware/                 # 企业中间件
│   ├── pages/                      # 企业自定义页面
│   ├── api/                        # 企业 API 文档
│   ├── feature/                    # Feature Flag
│   │   └── features.ts             #   功能开关配置
│   └── README.md
├── docker/                         # Docker 部署
└── docs/custom-development-guide.md # 本文档
```

### Git 分支策略

```
upstream/dify (上游远程)
      │
      │  定期同步
      ↓
enterprise/main (企业定制主线)
      ├── feature/branding   (品牌定制)
      ├── feature/hooks      (Hook 扩展)
      └── feature/trim       (功能裁剪)
```

**升级流程**:

```bash
# 1. 配置上游远程
git remote add upstream https://github.com/langgenius/dify.git

# 2. 拉取并合并
git fetch upstream
git merge upstream/main

# 3. 解决冲突后，重新应用补丁
bash enterprise/config/scripts/apply-patches.sh

# 4. 验证
bash enterprise/config/scripts/verify-merge.sh

# 5. 重新部署品牌资源
bash enterprise/config/scripts/apply-branding.sh
```

---

## 二、品牌标识替换

### 第一层：Logo 资源（零冲突）

品牌资产存放在 `enterprise/branding/assets/`，通过脚本部署到 `web/public/`：

```bash
bash enterprise/config/scripts/apply-branding.sh
```

| 资源文件 | 用途 |
|---------|------|
| `logo.svg` | 主 Logo |
| `logo-site.png` / `logo-site-dark.png` | 站点 Logo（亮/暗色） |
| `logo-monochrome-white.svg` | 单色白色 Logo |
| `favicon.ico` | 网站图标 |
| `icon-*.png` | PWA 图标（72px ~ 512px） |

### 第二层：品牌名称（配置化）

统一品牌配置位于 `enterprise/branding/config.ts`：

```typescript
export const branding = {
  APP_NAME: process.env.NEXT_PUBLIC_APP_NAME ?? 'Dify',
  COMPANY: process.env.NEXT_PUBLIC_COMPANY_NAME ?? 'Dify',
  FOOTER: process.env.NEXT_PUBLIC_FOOTER_TEXT ?? '',
  POWERED_BY: process.env.NEXT_PUBLIC_POWERED_BY ?? '',
  LICENSE_URL: process.env.NEXT_PUBLIC_LICENSE_URL ?? '...',
  PRIVACY_URL: process.env.NEXT_PUBLIC_PRIVACY_URL ?? '...',
  TERMS_URL: process.env.NEXT_PUBLIC_TERMS_URL ?? '...',
}
```

前端组件统一读取 `APP_NAME`（来自 `web/config/index.ts`），不再硬编码 "Dify"。

**已修改的上游文件**（低冲突，通过 env 变量控制）：

| 文件 | 修改内容 |
|------|---------|
| `web/env.ts` | 新增 `NEXT_PUBLIC_APP_NAME` 环境变量 |
| `web/config/index.ts` | 新增 `APP_NAME` 常量导出 |
| `web/app/layout.tsx` | meta 标签 `apple-mobile-web-app-title` 改为 `APP_NAME` |
| `web/hooks/use-document-title.ts` | 文档标题 fallback 改为 `APP_NAME` |
| `web/app/components/main-nav/index.tsx` | 导航 Logo alt 改为 `APP_NAME` |
| `web/app/components/header/account-about/index.tsx` | 版权信息改为 `APP_NAME` |
| `web/app/components/base/logo/dify-logo.tsx` | Logo 默认 alt 改为 `APP_NAME` |

### 第三层：后端 Branding（社区版支持）

后端新增 `BrandingConfig`（`api/configs/feature/__init__.py`），让社区版也支持品牌定制：

```env
BRANDING_ENABLED=true
BRANDING_APPLICATION_TITLE=企业AI平台
BRANDING_WORKSPACE_LOGO=https://example.com/logo.png
BRANDING_LOGIN_PAGE_LOGO=https://example.com/login-logo.png
BRANDING_FAVICON=https://example.com/favicon.ico
```

`feature_service.py` 新增 `_fulfill_branding_from_env()` 方法，在 `BRANDING_ENABLED=true` 时自动填充 branding 字段。

### 第四层：i18n 文本替换

```bash
# 构建前批量替换 i18n 中的 "Dify"
NEXT_PUBLIC_APP_NAME="企业AI平台" bash enterprise/config/scripts/replace-branding-text.sh
```

---

## 三、功能/接口定制

### 核心原则：不修改已有 API，新增 `/enterprise/*` 命名空间

### 3.1 企业 API 控制器

所有企业接口位于 `api/controllers/enterprise/`，通过独立 Flask Blueprint 注册：

```
api/controllers/enterprise/
├── __init__.py          # Blueprint + Namespace 定义
└── health.py            # 示例: 健康检查端点
```

路由前缀：`/console/api/enterprise/*`

Blueprint 在 `api/extensions/ext_blueprints.py` 中注册，与上游 Blueprint 完全隔离。

**新增企业接口示例**：

```python
# api/controllers/enterprise/license.py
from controllers.enterprise import enterprise_ns
from flask_restx import Resource

@enterprise_ns.route("/license")
class LicenseResource(Resource):
    def get(self):
        return {"status": "active", "expiry": "2025-12-31"}
```

然后在 `__init__.py` 的 `RESOURCE_MODULES` 中添加 `"controllers.enterprise.license"`。

### 3.2 企业服务层

企业业务逻辑建议放在 `api/enterprise/` 下（Python 可导入位置），不污染 `api/services/`：

```
api/enterprise/
├── hooks.py              # Hook 系统
├── auth_service.py       # 企业 SSO / LDAP 认证
├── license_service.py    # 许可证管理
├── audit_service.py      # 审计日志
└── model_router.py       # 国产模型路由
```

### 3.3 Hook 扩展系统

Hook 允许在不修改上游代码核心逻辑的情况下注入企业行为。

**后端 Hook**（代码: `api/enterprise/hooks.py`）：

```python
from enterprise.hooks import enterprise_hooks

# 在上游代码中注入（通过最小 Patch）
enterprise_hooks.after_login(user)

if not enterprise_hooks.before_chat(tenant_id, message):
    abort(403)
```

企业实现自定义 Hook Provider：

```python
class MyEnterpriseHooks:
    def after_login(self, user):
        audit_log("login", user_id=user.id)

    def before_chat(self, tenant_id, message) -> bool:
        return not is_sensitive(message)

register_enterprise_hooks(MyEnterpriseHooks())
```

| Hook | 触发时机 | 返回值 |
|------|---------|--------|
| `after_login` | 用户登录成功后 | void |
| `before_chat` | 发送聊天消息前 | bool (False = 阻止) |
| `after_workflow` | 工作流执行完成后 | void |
| `before_knowledge_index` | 知识库文档索引前 | bool (False = 阻止) |

**前端 Hook**（代码: `enterprise/hooks/use-enterprise.ts`）：

```tsx
import { useEnterpriseHook } from '@enterprise/hooks/use-enterprise'

const { beforeChat, afterLogin } = useEnterpriseHook()
```

### 3.4 代码改造原则

| 类型 | 策略 | 是否推荐 |
|------|------|---------|
| Logo / 品牌名 | 配置化 | ✅ |
| 新页面 | `enterprise/pages/` | ✅ |
| 新接口 | `api/controllers/enterprise/` | ✅ |
| 新数据库表 | 新 migration | ✅ |
| Hook 扩展 | `api/enterprise/hooks.py` | ✅ |
| Feature Flag | `enterprise/feature/features.ts` | ✅ |
| 修改核心逻辑 | 小粒度 Patch + Hook | ✅ |
| 删除源码 | 不推荐 | ❌ |
| 全局替换 Dify | 不推荐 | ❌ |
| 修改已有 API | 不推荐 | ❌ |

---

## 四、上游合并策略

### 冲突风险等级

| 风险 | 内容 | 策略 |
|------|------|------|
| 无冲突 | `enterprise/`、新增文件 | 直接新增 |
| 低冲突 | `env.ts`、`config/index.ts`、env 配置 | 追加式修改 |
| 中冲突 | `layout.tsx`、`use-document-title.ts`、`account-about` | Patch 管理 |
| 高冲突 | `core/`、`workflow`、DB model | 尽量避免 |

### Patch 管理

```bash
# 生成补丁
bash enterprise/config/scripts/generate-patches.sh

# 应用补丁（升级后）
bash enterprise/config/scripts/apply-patches.sh

# 验证
bash enterprise/config/scripts/verify-merge.sh
```

---

## 五、功能裁剪

### Feature Flag 方式（推荐）

通过 `enterprise/feature/features.ts` 控制功能可见性，不删除源码：

```typescript
export const features = {
  ENABLE_GITHUB: process.env.NEXT_PUBLIC_ENABLE_GITHUB !== 'false',
  ENABLE_GOOGLE: process.env.NEXT_PUBLIC_ENABLE_GOOGLE !== 'false',
  ENABLE_MARKETPLACE: process.env.NEXT_PUBLIC_ENABLE_MARKETPLACE !== 'false',
  ENABLE_BILLING: process.env.NEXT_PUBLIC_ENABLE_BILLING !== 'false',
  // ...
}
```

### 环境变量裁剪

在 `enterprise/config/custom.env` 中配置：

| 裁剪项 | 环境变量 | 说明 |
|--------|---------|------|
| Marketplace | `MARKETPLACE_ENABLED=false` | 插件市场 |
| Creators Platform | `CREATORS_PLATFORM_FEATURES_ENABLED=false` | 创作者平台 |
| GitHub/Google OAuth | `ENABLE_SOCIAL_OAUTH_LOGIN=false` | 社交登录 |
| Billing | `BILLING_ENABLED=false` | 计费系统 |
| Trial App | `ENABLE_TRIAL_APP=false` | 试用应用 |
| Explore Banner | `ENABLE_EXPLORE_BANNER=false` | 探索横幅 |
| Collaboration | `ENABLE_COLLABORATION_MODE=false` | 协作模式 |
| Sentry | `SENTRY_DSN=` | 错误追踪 |
| Amplitude | `NEXT_PUBLIC_AMPLITUDE_API_KEY=` | 数据分析 |
| Zendesk | `NEXT_PUBLIC_ZENDESK_WIDGET_KEY=` | 客服组件 |
| 更新检查 | `CHECK_UPDATE_URL=` | 版本更新 |

### 国内企业适配

| 适配项 | 方案 |
|--------|------|
| 向量数据库 | OceanBase / AnalyticDB / 腾讯云向量数据库 |
| 对象存储 | 阿里云 OSS / 腾讯 COS / 华为 OBS |
| 邮件服务 | `MAIL_TYPE=smtp` |
| 模型提供商 | 插件接入通义千问、文心一言、智谱、DeepSeek |
| OAuth | 保留 OIDC / CAS / LDAP，关闭 GitHub / Google |
| NPM 镜像 | Dockerfile 启用 taobao registry |
| Alpine 镜像 | Dockerfile 启用 aliyun mirror |

---

## 六、实施路线图

### 第一阶段：品牌隔离
1. 提取品牌配置到 `enterprise/branding/config.ts`
2. 替换 `enterprise/branding/assets/` 中的品牌资源
3. 修改前端组件读取配置（已完成）
4. 后端新增 `BrandingConfig`（已完成）

### 第二阶段：扩展层建设
1. 建立 `enterprise/` 目录结构（已完成）
2. 引入 Hook 系统（已完成）
3. Feature Flag 配置中心（已完成）
4. 企业 API Blueprint 注册（已完成）

### 第三阶段：功能定制
1. 通过 Hook 实现企业认证、权限、审计
2. 新增企业专属接口（`api/controllers/enterprise/`）
3. 国产模型接入
4. 企业自定义页面

### 第四阶段：升级体系
1. 保持与上游 Git 历史一致
2. 企业修改限制在扩展层 + 少量 Patch
3. 建立升级验证清单（`enterprise/config/scripts/verify-merge.sh`）
4. 关键流程回归测试

---

## 七、关键文件清单

### 品牌定制（已完成）
- `web/env.ts` — `NEXT_PUBLIC_APP_NAME` 环境变量
- `web/config/index.ts` — `APP_NAME` 常量
- `web/app/layout.tsx` — meta 标签
- `web/hooks/use-document-title.ts` — 文档标题
- `web/app/components/main-nav/index.tsx` — 导航 Logo
- `web/app/components/header/account-about/index.tsx` — 关于页版权
- `web/app/components/base/logo/dify-logo.tsx` — Logo 组件
- `api/configs/feature/__init__.py` — `BrandingConfig`
- `api/services/feature_service.py` — `_fulfill_branding_from_env()`

### 扩展层（已创建）
- `enterprise/branding/config.ts` — 统一品牌配置
- `enterprise/feature/features.ts` — Feature Flag
- `enterprise/hooks/use-enterprise.ts` — 前端 Hook
- `api/enterprise/hooks.py` — 后端 Hook 系统
- `api/controllers/enterprise/__init__.py` — 企业 API Blueprint
- `api/controllers/enterprise/health.py` — 健康检查示例
- `api/extensions/ext_blueprints.py` — Blueprint 注册

### 配置层（已创建）
- `enterprise/branding/assets/` — 品牌资源
- `enterprise/config/custom.env` — 定制环境变量
- `enterprise/config/patches/` — 补丁文件
- `enterprise/config/scripts/` — 自动化脚本（6 个）
