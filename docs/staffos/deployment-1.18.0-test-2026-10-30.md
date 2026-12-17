# 1.18.0 独立部署验收

## 部署信息

- 测试环境为 Ubuntu 22.04，x86_64，Studio 通过独立入口访问。
- 独立目录：`/opt/agent-studio-1.18.0-test`。
- Compose 项目：`agentstudio118test`，配置位于 `src/docker/.env` 与 `src/docker/compose.test.yaml`。
- 源码基线包含 Dify `1.18.0`，以兼容 OpenAI API 的服务运行 `qwen3`。
- 使用本地账号登录、独立 PostgreSQL、Redis、pgvector 和存储。验收环境关闭了统一门户集成。

## 已验证结果

| 项目 | 证据与结果 |
| --- | --- |
| 新库迁移 | 从空库完整执行迁移，当前唯一版本为 `f1e8a0c3d926`，未使用 stamp 跳过迁移 |
| 浏览器登录 | 实际输入账号密码，进入总览、应用中心、模型服务与 Agent 列表 |
| 模型插件 | 官方 `langgenius/openai_api_compatible` 0.0.73，包签名验证通过，模型凭据验证成功 |
| 工作流调试 | 开始 → Python 计算 → qwen3 → 输出，四节点成功，输出 `answer=45`、`calculated=45`，耗时约 2.48 秒 |
| 已发布服务 API | 带应用 API Key 调用 `/v1/workflows/run` 成功，同样输出 `45`，耗时约 2.27 秒 |
| 浏览器运行 | 从已安装应用页面点击“运行”，四节点显示成功并呈现两项结果 `45` |
| 知识库 | 文本入库、异步索引 completed、关键词查询 `STUDIO118-OK` 实际命中文档 |
| Agent 终端 | 浏览器构建对话实际执行 Python，计算 1 到 10 之和为 `55` 并写文件；直接进入沙箱核验文件内容，首轮耗时 9.13 秒 |
| Agent 重启恢复 | 重启 Agent 后端与本地沙箱，刷新页面恢复原对话；同一会话实际执行终端读取原文件并返回 `55`，耗时 8.50 秒，文件哈希保持一致 |
| 服务状态 | 14 个服务运行；API、数据库、Redis、代码沙箱、本地 Agent 沙箱的已配置健康检查通过；权限初始化容器退出码为 0；pgvector 可用扩展版本为 0.8.2 |

验收保留了工作流、知识库文档和 Agent 构建对话。已核对工作区中 `deployment-acceptance.txt` 在重启前后的 SHA-256 一致。

当前采用上游 COMMUNITY 部署模式：Agent 构建入口可用，独立预览按钮由上游功能开关限制；本次未开启 Agent Knowledge FS。上述普通知识库验收采用 economy 关键词索引，不需要嵌入模型。

## 构建与配置处理

1. 国内 Dockerfile 的 `uv sync --frozen` 仍使用锁文件中的海外制品 URL。构建副本改用国内镜像下载，版本与 SHA-256 不变，仓库锁文件不变。
2. Agent 镜像的 virtualenv 已经通过 `COPY --chown` 设置所有者，移除重复递归 chown，避免将整个依赖目录再次写入镜像层。
3. Agent 沙箱新增 Puppeteer 浏览器下载镜像参数，并将浏览器缓存放到最终运行用户可读取的工具目录。该服务器构建使用 npmmirror 的 Chrome for Testing 镜像。
4. 服务器访问 GitHub/raw.githubusercontent.com 不稳定，API 测试构建使用固定提交的 Git bundle，以及通过官方 SHA-256 清单校验的 NLTK 数据。构建覆盖文件为 `src/api/Dockerfile.test`，资源清单为 `artifacts/nltk-resource-manifest.json`。
5. 生成随机 Redis 密码时同步生成 `CELERY_BROKER_URL`；同步代码沙箱和向量库的服务端/客户端凭据；Agent 专用根密钥使用 32 字节的无填充 base64url 编码。
6. 测试 Nginx 使用 Alpine 镜像，通过 `sh` 执行仓库中的 POSIX 兼容启动脚本。API/Worker 禁用运行时字节码写入，以减少该主机的磁盘日志等待。
7. 仓库默认关闭在线插件市场，保留该配置；通过官方签名包安装模型插件，未关闭签名校验。

## 运维与证据

在服务器执行：

```sh
cd /opt/agent-studio-1.18.0-test/src/docker
docker compose -p agentstudio118test -f docker-compose.yaml -f compose.test.yaml ps
docker compose -p agentstudio118test -f docker-compose.yaml -f compose.test.yaml logs --tail 100 api worker agent_backend
docker compose -p agentstudio118test -f docker-compose.yaml -f compose.test.yaml up -d
```

构建和启动日志位于 `logs/`；验收响应、插件清单、资源哈希和账号资料位于 `artifacts/`。其中账号、Cookie、API Key 文件含凭据，不应复制进 Git 或普通验收报告。

本次验证范围为全新独立部署和上述功能链路，不代表已有业务数据原地升级、嵌入模型向量检索、所有可选工具或负载/高可用测试已经通过。
