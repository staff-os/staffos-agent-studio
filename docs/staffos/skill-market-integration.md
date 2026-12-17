# 技能市场接入 StaffOS Platform

Studio 从 SkillHub 搜索、预览、安装和检查更新。导入后仍使用工作空间现有技能格式与发布流程，也保留已安装技能的版本和来源记录。

## 部署

- 启用 `STAFFOS_PLATFORM_ENABLED=true` 和 `STAFFOS_SKILL_MARKET_ENABLED=true`。
- 在 StaffOS Platform 网关配置 `/skillhub` 路由，将请求转给能够校验 StaffOS BFF 会话的 SkillHub 服务。Studio 默认使用 `STAFFOS_PLATFORM_GATEWAY_URL` 下的该路由。`STAFFOS_SKILL_MARKET_URL` 可指定部署方的可信同等入口。
- 市场服务根据 StaffOS IAM 身份及其技能权限返回可访问的技能。Studio 在安装和更新时仍校验目标工作空间的技能权限。市场会话失效时，页面提示重新登录门户。
- 安装时校验下载包指纹及解压限制。下载跳转到对象存储时不携带门户 Cookie。

## 接口

| 功能 | SkillHub 路由 |
|---|---|
| 搜索、详情、版本、文件预览 | `/api/web/skills` |
| 解析具体版本、下载、检查更新 | `/api/cli/v1/skills` |

现有安装数、版本信息和工作空间内容沿用原数据。网关、市场和其鉴权适配需一起验证，Studio 的单元测试覆盖网关 Cookie、会话失效、安装与更新响应。
