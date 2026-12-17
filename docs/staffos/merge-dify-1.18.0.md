# Dify 1.18.0 合并记录

日期：2026-10-30。

目标为本仓库 `main`，合并前提交 `223097a3bacb273ec4d1b391e8caf1e746f09188`。
来源为已有分支 `1.18.0`，提交 `50abea97062110044f15d0e03ccecadd9ccc87ca`。
采用保留双方历史的 merge，不改写已有提交。

## 兼容处理

- 将StaffOS Platform资源权限钩子迁移到 `services/rbac/members.py`，知识库权限迁移到新版 service 路径；保留批量资源权限覆盖，并增加经过新服务入口的授权回归测试。
- 将 SSO 账号创建、工作区成员加入和登录切换到新的账号与工作区服务，保持门户身份绑定及本地管理员入口。
- 将运行总览的工作流启动钩子迁移到 `services/workflow_persistence.py`，停止操作改用新版 `send_abort_command`。
- 保留 MCP 调用允许内部提交的 Session 行为，同时保留上游新增的身份复核。
- 托管 Agent 使用官方 `SessionSnapshot`，旧快照交由官方 v1→v2 迁移；资源导入调用新版公开方法 `resolve_package_soul`。
- 将沙箱离线依赖开关接入新版运行时 `Services`，保留企业 SandboxSpec、中文字体提示、权限、品牌、内嵌布局和外链开关。
- 适配图标、对话框操作区、toast、i18n 命名空间及新版测试接口；保留企业端尚无生成契约的 PUT 请求方法。
- Docker Compose 中的企业镜像标签更新为 `1.18.0-fix`。国内构建配方同步 Python 3.13、Node 24.22.1；Agent 配方使用与上游一致的 trixie，以满足 OpenShell 的 glibc 要求。
- 新增空操作迁移 `f1e8a0c3d926`，汇合上游 `b9d3f7a5c102` 与企业 `3c9d5e7a1b42` 两个迁移头，不改写历史迁移。图检查确认单一 head，且无缺失父版本。
- 更新注入点台账、依赖锚点和 Docker ignore 镜像副本。

## 上游行为变化

1.18.0 原生 Pydantic AI 运行时移除了旧 Agenton `DeferredToolCall` / AskHuman 暂停事件。托管运行不再引用已删除的事件类。官方快照迁移会移除旧 `ask_human` 槽并修复历史中的中断调用，不能将本次合并理解为保留旧暂停协议。对应的旧模拟暂停测试改为官方快照迁移回归。

## 验证

- API 企业功能、模型及新版 RBAC 单元测试：800 项通过。
- 前端企业功能、SSO、命令面板、插件安装及根布局：39 个文件、372 项通过。
- Agent Shell、企业后端及 SandboxSpec：81 项通过。
- Web TypeScript 检查通过；开发代理构建通过。
- 修改的 API Python 文件及核查脚本 Ruff 检查通过。
- `scripts/staffos_verify.py --base refs/heads/1.18.0` 通过：168 个注入点、82 个上游符号、2 组镜像文件，无未登记差异。
- 全仓格式检查通过。

## 验证限制

完整 `vp run -w check` 的 lint 阶段尚未通过：212 errors、1267 warnings。主要是既有企业对话框样式与新版 `shadcn/no-restyle`、尚无生成契约的企业接口与 `typescript/no-deprecated` 等规则冲突。本次未通过添加全局排除或更新 suppression 基线隐藏这些问题，CI 仍可能因此失败。

未构建生产 Docker 镜像，未执行真实数据库升级、服务集成测试或上线部署。`1.18.0-fix` 是本次合并后的目标构建标签，不表示镜像已经发布。暂存差异中的单个 SVG EOF 空行提示来自上游源提交，本次没有改写该资源。
