# 代码质量保障体系

本文把仓库里分散在 `AGENTS.md`、`Makefile`、提交钩子、`.github/workflows/`、`scripts/` 和
`docs/staffos/` 里的代码质量措施整合到一处。内容按**编码前 → 提交前 → CI → 合并后**四个阶段组织，
每项措施都标明是**自动执行**还是**需要手动执行**，以及在本 fork 里**是否真的生效**。

> 核对基准：`main` @ `1be5a8909a`（2026-12-02）。措施绝大多数继承自上游 Dify，
> 本 fork 自己加的是第 2.4 节的定制约束和 `scripts/staffos_verify.py` 等少数几项。
> 第 8 节列出的是**设计上存在、但在本 fork 里没有跑起来**的环节——读这篇文档时请先看那一节。

## 目录

1. [总览](#1-总览)
2. [编码前：规范与约定](#2-编码前规范与约定)
3. [提交前：本地检查](#3-提交前本地检查)
4. [CI：PR 与合并队列](#4-cipr-与合并队列)
5. [合并后：主干、定时与发布](#5-合并后主干定时与发布)
6. [E2E 与集成测试](#6-e2e-与集成测试)
7. [自动 / 手动 汇总矩阵](#7-自动--手动-汇总矩阵)
8. [本 fork 的落地现状与缺口](#8-本-fork-的落地现状与缺口)
9. [改进建议](#9-改进建议)
10. [常用命令速查](#10-常用命令速查)

---

## 1. 总览

图例：🟩 **自动执行**（钩子或 CI 触发，无需人工）　🟧 **手动执行**（需要人主动运行或判断）　
⬜ 虚线框 = **本 fork 中未生效或依赖外部条件**（原因见第 8 节）。
上游发布新版本时，合并上游会让整条链路从「编码前」重新走一遍。

```mermaid
flowchart TB
    subgraph S0["① 编码前"]
        direction TB
        A1["阅读 AGENTS.md<br/>与后端架构文档"]:::manual
        A2["企业定制约束<br/>上游只追加 · [staffos] 标记 · 登记台账"]:::manual
        A3["按需加载 Agent Skills<br/>组件设计 / 测试 / 后端评审"]:::manual
        A4["编辑器配置<br/>.editorconfig · .vscode"]:::auto
    end

    subgraph S1["② 提交前"]
        direction TB
        B1["git commit 触发<br/>pre-commit: vp staged"]:::auto
        B2["make lint / type-check / test"]:::manual
        B3["vp run -w check<br/>前端定向测试"]:::manual
        B4["staffos_verify.py<br/>注入点台账核对"]:::manual
    end

    subgraph S2["③ CI · PR / 合并队列"]
        direction TB
        C1["Main CI Pipeline<br/>按路径分流 · 失败即关"]:::inactive
        C2["Style Check<br/>导入边界 · 守卫脚本 · 类型 · lint"]:::inactive
        C3["单测 / 浏览器测试 / E2E<br/>迁移 / VDB / 覆盖率"]:::inactive
        C4["PR 标题 · Pyrefly 差异<br/>图片优化 · 标签"]:::inactive
        C5["代码评审<br/>CODEOWNERS · RADAR"]:::inactive
    end

    subgraph S3["④ 合并后"]
        direction TB
        D1["push main：镜像构建<br/>外部运行时 E2E · i18n 同步"]:::inactive
        D2["定时：VDB 全量 · Dependabot · stale"]:::auto
        D3["上游合并后核对<br/>staffos_verify --base · 合并记录"]:::manual
        D4["迁移验收 · 沙箱网关 smoke"]:::manual
    end

    S0 --> S1 --> S2 --> S3

    classDef auto fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef manual fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef inactive fill:#f3f4f6,stroke:#9ca3af,color:#4b5563,stroke-dasharray:5 4
```

四个阶段的分工：

| 阶段 | 解决什么问题 | 主要手段 | 自动程度 |
|------|------------|---------|---------|
| 编码前 | 让代码一开始就写对：架构边界、类型契约、企业定制不污染上游 | 分层 `AGENTS.md`、架构文档、Skills、注入点台账规则 | 几乎全靠人（或 AI Agent）遵守 |
| 提交前 | 在代码离开本机前拦住格式、lint 和明显错误 | pre-commit 钩子自动修格式；`make` / `vp` 命令手动跑 | 格式化自动，类型检查和测试手动 |
| CI | 对每个 PR 做完整、可复现、不可绕过的验证 | `main-ci.yml` 编排 9 个必需检查 + 若干 PR 级工作流 | 全自动（前提是走 PR） |
| 合并后 | 发现只有在主干、真实环境或长周期才暴露的问题 | 主干 E2E、镜像构建、定时任务、上游合并核对 | 主干/定时自动，上游合并与验收手动 |

---

## 2. 编码前：规范与约定

这一阶段没有任何机器检查，全部是**手动**——靠开发者或 AI Agent 先读、后写。但后面几乎每一道自动检查
都是在执法这里写下的规则，所以它是整个体系的源头。

### 2.1 分层的 `AGENTS.md`

仓库按「离改动文件最近的 `AGENTS.md` 优先」组织规范，根文件只放全局约定：

| 文件 | 管什么 | 关键规则摘录 |
|------|-------|------------|
| [`AGENTS.md`](../../AGENTS.md) | 全仓 | 后端命令一律 `uv run --project api`；集成测试只在 CI 跑；重型任务（全量 Vitest、`next build`、全量后端测试）先征得同意或限资源 |
| [`api/AGENTS.md`](../../api/AGENTS.md) | 后端 | 见 2.2 |
| [`web/AGENTS.md`](../../web/AGENTS.md) | 前端 | 见 2.3 |
| `dify-agent/`、`cli/`、`e2e/`、`packages/dify-ui/` 下各自的 `AGENTS.md` | 对应子项目 | 子项目的命令、测试与组件契约 |

后端改动前还必须读四篇架构文档：[架构](../BACKEND_ARCHITECTURE.md)、[仓储](../BACKEND_REPOSITORIES.md)、
[SQLAlchemy](../BACKEND_SQLALCHEMY.md)、[数据库表结构](../BACKEND_DATABASE_SCHEMA.md)。

### 2.2 后端编码规则（`api/AGENTS.md`）

- **分层边界**：controller 不写业务、不直接碰持久化；service 依赖消费方定义的端口而不是 ORM；
  domain 不做 I/O；`api/core/` 只迁出不新增。→ CI 中由 **Import Linter** 与 **controller SQLAlchemy 守卫**执法。
- **类型契约**：`T | None` 每个分支都要有语义；不用 `typing.cast`、不绕过构造器；新模型继承 `models.base.TypeBase`。
  → 由 **pyrefly** 与 `check_no_new_cast` / `check_no_new_constructor_bypass` / `check_no_new_base_model` 执法。
- **外部边界**：配置走 `configs.dify_config`，存储走 `ext_storage`，出网 HTTP 走 `core.helper.ssrf_proxy`；
  billing/SaaS 只能调生成的 `services/billing_client`。→ 由 Ruff 的 TID251（banned-api）执法。
- **契约写进代码**：新增或修改的函数要在 docstring 里写前置/后置条件；不变量写在拥有它的模块、类或函数上；
  不用 `continue` / `break`。→ **无自动检查**，靠评审。

### 2.3 前端编码规则（`web/AGENTS.md`）

- 新接口一律用生成的 `consoleQuery` / `consoleClient`，不手写 REST helper 或 DTO 镜像。
- 用户可见文案必须走 `web/i18n/locales/en-US/` 的 key，并同步所有语言。→ CI 中由 i18n 类型检查部分执法。
- 优先使用 `@langgenius/dify-ui/*` 原语；表单、按钮、浮层、键盘、无障碍命名各有契约文档。
- 自动化测试策略以 `web/docs/test.md` 为唯一准绳；静态检查说明在 `web/docs/lint.md` 与 `packages/tooling/README.md`。

### 2.4 企业定制约束（本 fork 自有）

来自 [README.md](README.md) 与 [injection-points.md](injection-points.md)，目的是**让每次合并上游都可控**：

1. **上游文件只能追加，不能改写既有逻辑**；每一处改动都要在代码里打 `[staffos]` 标记，并**先登记**进注入点台账。
2. 企业逻辑一律放企业命名空间（`api/staffos/`、`web/staffos/` 等），那里不计入冲突面。
3. 所有企业开关默认关闭，不配置时行为与上游一致，上游测试不受影响；新增开关不要给 zod `.default()`。
4. 台账长度是健康度指标（当前约 200 行），新增前先问「上游有没有现成组件可以只包一次」。

这些约束的执法工具是 `scripts/staffos_verify.py`（见 3.2、5.3），**它目前只能手动运行**。

### 2.5 AI Agent Skills

`.agents/skills/`（`.claude/skills/` 下是指向它们的链接）提供四个按需加载的技能，由 Agent 根据任务**自行触发**：

| Skill | 何时用 |
|-------|-------|
| `how-to-write-component` | 前端组件涉及归属、状态、数据流、副作用决策时 |
| `frontend-testing` | 写或改 `web/`、`packages/dify-ui/` 下的 Vitest / RTL 测试 |
| `e2e-cucumber-playwright` | 写或改 `e2e/` 下的 Cucumber + Playwright 用例 |
| `backend-code-review` | **用户明确要求**评审 `api/` 代码时 |

### 2.6 环境一致性（自动）

- `.editorconfig` 统一缩进、换行和行尾；`.vscode/` 提供推荐设置。
- 依赖锁定：`api/uv.lock`、`pnpm-lock.yaml`；`package.json` 锁定 `node ^24.22.3` 与 `pnpm@12.18.0`。
  CI 里 `uv lock --check` 会拒绝与 `pyproject.toml` 不一致的锁文件。

---

## 3. 提交前：本地检查

```mermaid
flowchart TD
    Start(["开发完成，准备提交"]) --> Manual

    subgraph Manual["手动自检（建议在 commit 前）"]
        direction TB
        M1{"改了哪里？"}:::manual
        M1 -->|api/| MA["make lint<br/>ruff · 响应契约 · 守卫脚本 · import-linter · dotenv"]:::manual
        MA --> MB["make type-check<br/>pyrefly"]:::manual
        MB --> MC["make test TARGET_TESTS=…<br/>定向单测"]:::manual
        M1 -->|web/ packages/| MD["vp run -w check<br/>oxfmt · oxlint · eslint · TS 诊断"]:::manual
        MD --> ME["vp test 定向用例"]:::manual
        M1 -->|dify-agent/| MF["make -C dify-agent check / typecheck"]:::manual
        M1 -->|staffos-sandbox-gateway/| MG["make test / make lint"]:::manual
        M1 -->|"上游文件（非企业命名空间）"| MH["打 [staffos] 标记 + 登记台账<br/>python scripts/staffos_verify.py"]:::manual
    end

    Manual --> Commit["git commit"]
    Commit --> Hook{"pre-commit 钩子已安装？<br/>git config core.hooksPath 非空"}
    Hook -->|否| Done
    Hook -->|是| InOp{"处于 merge / rebase /<br/>cherry-pick / revert 中？"}:::auto
    InOp -->|是| Skip["跳过暂存区检查<br/>交给 CI"]:::auto
    InOp -->|否| Staged["vp staged<br/>只处理暂存文件"]:::auto

    Staged --> T1["JS/TS：vp check --fix"]:::auto
    Staged --> T2["JSON/MD/YAML：eslint --fix + vp fmt"]:::auto
    Staged --> T3["CSS/HTML/MDX 等：vp fmt"]:::auto
    Staged --> T4["api/**/*.py：ruff format → check --fix → format"]:::auto
    Staged --> T5["dify-agent/**/*.py：ruff check --fix → format"]:::auto
    Staged --> T6[".vite-hooks/*：sh -n 语法检查"]:::auto

    T1 & T2 & T3 & T4 & T5 & T6 --> Result{"有无法自动修复的错误？"}
    Result -->|有| Fail["提交被拒，修复后重试"]
    Result -->|无| Done(["提交成功"])
    Skip --> Done

    classDef auto fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef manual fill:#ffedd5,stroke:#ea580c,color:#7c2d12
```

### 3.1 自动：pre-commit 钩子

| 项 | 说明 |
|----|------|
| 安装方式 | `pnpm install` 时 `prepare` 脚本执行 `vp config`，安装 `.vite-hooks/` 里的钩子。**没跑过 `pnpm install` 的克隆没有钩子。** 用 `git config core.hooksPath` 自查，输出为空即未安装 |
| 钩子内容 | [`.vite-hooks/pre-commit`](../../.vite-hooks/pre-commit) 调 `vp staged`；规则定义在 [`packages/tooling/repository.config.ts`](../../packages/tooling/repository.config.ts) 的 `staged` 段 |
| 检查范围 | **只处理暂存文件**，且以「自动修复 + 格式化」为主 |
| 不做的事 | 不做类型检查（pyrefly / tsrs）、不跑测试、不跑守卫脚本和 import-linter、不跑 `staffos_verify` |
| 自动跳过 | merge、cherry-pick、revert、squash、rebase 进行中时直接放行，注释写明「CI validates the result」 |
| 可被绕过 | `git commit --no-verify` 可跳过；仓库没有任何服务端机制补位（见第 8 节） |

### 3.2 手动：提交前自检命令

PR 模板的检查清单要求：后端跑 `make lint && make type-check`，前端跑 `vp staged`。完整清单：

| 范围 | 命令 | 做什么 | 备注 |
|------|------|-------|------|
| 后端 | `make format` / `make check` | 仅 ruff 格式化 / 仅 ruff 检查 | |
| 后端 | `make lint` | ruff format + `check --fix`、Flask 响应契约 lint、4 个 ast-grep 守卫（spec mock / BaseModel / 构造器绕过 / cast）、import-linter、dotenv-linter | **会改文件** |
| 后端 | `make type-check` | pyrefly（可传 `PATH_TO_CHECK`），排除 `api/pyrefly-local-excludes.txt` 中的 19 项 | |
| 后端 | `make test TARGET_TESTS=./api/tests/<path>` | 定向单测；不带参数则全量单测（重型，先限资源） | Docker 依赖的集成测试属于 CI |
| 前端 | `vp run -w check` / `vp run -w check:fix` | oxfmt 格式、oxlint 规则、TS 诊断 + ESLint（JSON/MD/YAML）；结果按输入缓存 | 加 `--no-cache` 强制重跑 |
| 前端 | `vp run -r type-check` | 各包完整 tsconfig 范围的 tsrs 类型检查 | |
| 前端 | `pnpm -C web exec vp test run --project unit <路径过滤>` | 定向 Vitest | 全量 `unit` / `browser` 项目属于重型任务 |
| 前端 | `pnpm knip` | 死代码检查 | |
| dify-agent | `make -C dify-agent check` / `typecheck` | ruff + 类型检查 | |
| 沙箱网关 | `make -C staffos-sandbox-gateway test` / `lint` | `go test ./...` / `go vet ./...` | **CI 不覆盖**，只能手动 |
| 企业定制 | `python scripts/staffos_verify.py` | 台账锚点、上游符号与签名、镜像文件、未登记 `[staffos]` 标记 | **CI 不覆盖**，只能手动 |

---

## 4. CI：PR 与合并队列

> ⚠️ 本节描述的是仓库里**已配置**的 CI。它们由「向 `main` 发 PR」或「进入 `main` 的合并队列」触发；
> 本 fork 当前直接推送 `main`，这些检查**没有在企业代码上运行过**——详见第 8 节。

### 4.1 编排：`main-ci.yml`

```mermaid
flowchart TD
    PR(["PR 指向 main<br/>或进入 merge queue"]):::auto --> Pre["Skip Duplicate Checks<br/>相同内容已通过则跳过"]:::auto
    PR --> Chg["Check Changed Files<br/>dorny/paths-filter 按路径分类"]:::auto

    Pre & Chg --> Route{"按变更路径分流"}

    Route -->|api/| R1["Run API Tests"]:::auto
    Route -->|web/ packages/| R2["Run Web Tests"]:::auto
    Route -->|cli/ skills/| R3["Run CLI Tests"]:::auto
    Route -->|api/ web/ e2e/| R4["Run Web Full-Stack E2E"]:::auto
    Route -->|向量库相关| R5["Run VDB Tests"]:::auto
    Route -->|api/migrations/| R6["Run DB Migration Test"]:::auto
    Route -->|dify-agent-runtime/| R7["Run Sandbox Runtime Tests"]:::auto
    Route -->|dify-agent/| R8["Run Dify Agent Tests"]:::auto
    Route -->|始终调用| R9["Style Check<br/>内部再按路径启用子任务"]:::auto

    R1 --> F1["API Tests"]:::gate
    R2 --> F2["Web Tests"]:::gate
    R3 --> F3["CLI Tests"]:::gate
    R4 --> F4["Web Full-Stack E2E"]:::gate
    R5 --> F5["VDB Tests"]:::gate
    R6 --> F6["DB Migration Test"]:::gate
    R7 --> F7["Sandbox Runtime Tests"]:::gate
    R8 --> F8["Dify Agent Tests"]:::gate
    R9 --> F9["Python Style · Web Style<br/>TS Common · SuperLinter"]:::gate

    F1 & F2 & F3 & F4 & F5 & F6 & F7 & F8 & F9 --> Merge{"必需检查全部通过？"}
    Merge -->|是| OK(["允许合并"])
    Merge -->|否| Block(["阻止合并"])

    classDef auto fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef gate fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
```

蓝色节点是**稳定的必需检查名**（finalizer）。三个设计要点：

- **按路径分流**：没改到的部分直接报「跳过即成功」，不白跑；但每个必需检查名始终存在，分支保护规则不必随改动变化。
- **失败即关（fail closed）**：如果去重或路径分类这一步本身失败，finalizer 直接报失败；Style Check 里的每个子任务在分类失败时也拒绝跳过。
- **去重**：同一内容的较新运行会取消旧运行；但覆盖率要求每个新提交都重新生成，所以「已有成功运行」不会让新提交跳过。

### 4.2 Style Check 明细（`style.yml`）

| 子任务 | 触发 | 检查项 |
|-------|------|-------|
| **Python Style** | 改了 `api/`、守卫脚本或 `dify-agent/` | Import Linter（`api/.importlinter`，105 条分层/边界契约）、Flask 响应契约 lint（`--fail-on-mismatch`）、billing client 与快照一致性、8 个「不得新增」守卫（getattr、controller 直连 SQLAlchemy、session mock、spec mock、BaseModel、cast、构造器绕过、测试替身）、pyrefly 类型检查、dify-agent ruff 与类型检查、dotenv-linter |
| **Web Style** | 改了 `web/`、`e2e/`、`packages/` 等 | i18n 生成类型、Browser spec 策略、tsslint、knip 死代码（三种模式）；并行跑 **Web Build and Bundle Analysis**（完整 Vinext 构建并与基线比较包体积） |
| **TS Common** | 改了任何 TS 项目或工具配置 | `vp run -w check`（与本地同一套配置）、`vp run -r type-check`、`@dify/tooling` 自定义规则测试 |
| **SuperLinter** | 改了 `.sh`、YAML、Dockerfile、`dev/` 等 | bash / shellcheck、hadolint、editorconfig、XML、YAML（只校验变更文件） |

「不得新增」守卫是本仓库处理存量债务的核心手法：**不要求一次清零，但禁止增量**。多数守卫以 PR 的目标版本为基线，
只看本次新增的违规；`check_no_spec_mock` 例外，对未改动的文件也生效。前端同理，`oxlint-suppressions.json`
冻结了约 1,092 个文件的既有违规，新代码不能再往里加。

### 4.3 测试类检查明细

| 检查 | 内容 |
|------|------|
| **API Tests** | 先 `uv lock --check`；按历史耗时把单测切成 2 片并行跑（pytest-xdist），controller 测试单独一轮；收集分支覆盖率并上传 Codecov |
| **Web Tests** | Vitest `unit` 项目分片 + `browser` 项目（Chromium）分片、`dify-ui` 单测与 Storybook 测试、OpenAPI SDK 与 Next.js 适配器测试；各自上传覆盖率 |
| **Web Full-Stack E2E** | 构建生产 Web，起中间件与后端，跑 Cucumber + Playwright（Chromium 3 片）；同时校验所有活跃场景可解析 |
| **DB Migration Test** | 分别在 PostgreSQL 与 MySQL 上执行全部迁移，并验证离线迁移（生成 SQL）可用 |
| **VDB Tests** | 改到向量库代码时跑主要向量库的冒烟测试（全量每周定时跑，见第 5 节） |
| **Sandbox Runtime / Dify Agent / CLI Tests** | Go 单测 + golangci-lint + 集成测试 / Python 单测 / CLI 构建与覆盖率 |

**覆盖率门槛**（[`codecov.yml`](../../codecov.yml)）：按 `web`、`dify-ui`、`api`、`cli` 四个 flag 分别计算，
目标为 `auto`（不低于基线），容忍 1% 波动；删掉被覆盖的代码会相应调整基线，不算退步。

### 4.4 其他 PR 级工作流

这些不在 `main-ci` 编排里，触发条件各不相同。「检查失败」能否真正阻止合并，取决于分支保护是否把它列为必需检查：

| 工作流 | 触发 | 作用 | 失败时 |
|-------|------|------|---------|
| `semantic-pull-request.yml` | 任意 PR | PR 标题必须符合 Conventional Commits（`feat(scope): …`） | 检查失败 |
| `pyrefly-diff.yml` + `-comment` | 改了 `api/**/*.py` 的任意 PR | 对比 PR 与目标分支的 pyrefly 诊断，有差异时在 PR 下评论 | 仅评论，不失败 |
| `pyrefly-type-coverage.yml` + `-comment` | 同上 | 对比类型覆盖率并评论 | 仅评论，不失败 |
| `image-resources.yml` | 任意 PR | 检查图片资源是否已优化 | 检查失败 |
| `docker-build.yml` | 指向 `main` 且改了 Dockerfile / 依赖 | 试构建 api / web / runtime 镜像（amd64 + arm64） | 检查失败 |
| `tool-test-sdks.yaml` | 指向 `main` 且改了 `sdks/` | SDK 测试 | 检查失败 |
| `labeler.yml` / `size-labeler.yml` | 任意 PR | 按路径和改动行数打标签 | — |
| `hotfix-cherry-pick.yml` | 指向 `hotfix/**`、`lts/**` | 热修分支上的提交必须是从 `main` 用 `cherry-pick -x` 摘过来的 | 检查失败 |
| `autofix.yml` | 指向 `main` | 自动 ruff 修复、ast-grep 改写、重新生成 compose / OpenAPI / 前端契约并推回 PR | — **仅在 `langgenius/dify` 运行** |

### 4.5 代码评审

| 措施 | 方式 | 说明 |
|------|------|------|
| CODEOWNERS | 自动指派 | `.github/CODEOWNERS` 按路径指定评审人（**名单是上游维护者**，见第 8 节） |
| RADAR 评审规则 | 自动（若启用 Copilot 代码评审） | [`.github/instructions/code-review.instructions.md`](../../.github/instructions/code-review.instructions.md)：用 5 个维度的是/否判据（安全与租户隔离、数据与并发、架构与类型、影响面、测试缺口）给 PR 定级 Tier 0–3，只报 P0–P2 的确定缺陷 |
| `backend-code-review` Skill | 手动触发 | 用户明确要求时由 AI Agent 评审 `api/` 代码 |
| 人工评审 | 手动 | 最终是否合并 |

---

## 5. 合并后：主干、定时与发布

```mermaid
flowchart TD
    subgraph Push["push 到 main（自动）"]
        direction TB
        P0(["代码进入 main"]):::auto
        P0 --> P1["Build and Push API & Web<br/>多架构镜像 → Docker Hub"]:::inactive
        P0 --> P2["Post-Merge Checks<br/>外部运行时 E2E（Agent v2 相关路径）"]:::inactive
        P0 --> P3["改了 en-US 文案<br/>→ 触发多语言翻译同步"]:::inactive
        P0 --> P4["CLI Edge 构建 · KnowledgeFS CI"]:::inactive
        P1 --> P5["deploy/* 分支：自动部署到对应环境"]:::inactive
    end

    subgraph Cron["定时（自动）"]
        direction TB
        C1["VDB 全量测试<br/>每周一 03:00 UTC"]:::inactive
        C2["Dependabot<br/>每周检查 uv / Actions 依赖"]:::auto
        C3["stale<br/>每日清理陈旧 issue/PR"]:::inactive
    end

    subgraph Upstream["合并上游新版本后（手动）"]
        direction TB
        U1["git merge 上游版本"]:::manual
        U1 --> U2["python scripts/staffos_verify.py<br/>--base 上游版本分支"]:::manual
        U2 --> U3{"5 项核对全部通过？<br/>台账 · 镜像 · 上游符号 · 标记漂移 · 差异"}:::manual
        U3 -->|否| U4["修复注入点或补登记台账"]:::manual
        U4 --> U2
        U3 -->|是| U5["跑企业功能单测 / 前端测试 / 类型检查"]:::manual
        U5 --> U6["写合并记录<br/>docs/staffos/merge-dify-x.y.z.md<br/>含验证结果与验证限制"]:::manual
    end

    subgraph Release["发布与验收（手动）"]
        direction TB
        R1["make build-all 构建镜像"]:::manual
        R1 --> R2["部署到测试环境"]:::manual
        R2 --> R3["scripts/staffos/migration_acceptance.py<br/>隔离工作空间验收真实迁移"]:::manual
        R2 --> R4["staffos-sandbox-gateway: make smoke<br/>真实 Docker 下端到端"]:::manual
        R2 --> R5["按各定制文档的「上线验证」清单逐项核对"]:::manual
        R2 --> R6["手动触发的 E2E 工作流<br/>accessibility-e2e · cli-e2e · cli-smoke"]:::manual
    end

    Push ~~~ Cron ~~~ Upstream ~~~ Release

    classDef auto fill:#d1fae5,stroke:#059669,color:#064e3b
    classDef manual fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef inactive fill:#f3f4f6,stroke:#9ca3af,color:#4b5563,stroke-dasharray:5 4
```

### 5.1 push 到 `main` 时自动触发

| 工作流 | 作用 | 本 fork 中 |
|-------|------|-----------|
| `build-push.yml` | 构建并推送 api / web 多架构镜像（也响应 `deploy/**`、`build/**`、`release/e-*`、`hotfix/**` 与 tag） | 依赖 Depot 与 Docker Hub 凭据，需核实 |
| `post-merge.yml` | Agent v2 相关路径变化时，跑带外部运行时的全栈 E2E | 依赖 Depot 与密钥，需核实 |
| `trigger-i18n-sync.yml` → `translate-i18n-claude.yml` | `en-US` 文案变化后自动翻译其他语言 | 依赖密钥，需核实 |
| `cli-edge.yml`、`knowledge-fs-ci.yml` | CLI 边缘版本构建、KnowledgeFS 检查 | 同上 |
| `deploy-*.yml` | `deploy/*` 分支镜像构建完成后自动部署 | 上游内部环境，与本 fork 无关 |

### 5.2 定时任务

- **VDB 全量测试**（`vdb-tests-full.yml`）：每周一 03:00 UTC，覆盖 PR 阶段冒烟测试不跑的向量库。
- **Dependabot**（`.github/dependabot.yml`）：每周检查 `api/` 的 uv 依赖与 GitHub Actions 版本，自动开升级 PR。
- **stale**：每日标记并关闭陈旧 issue / PR。

### 5.3 上游合并后的核对（本 fork 的关键手动环节）

`scripts/staffos_verify.py` 是专门为本 fork 写的漂移检测，合并上游后**必须手动运行**：

| 检查 | 防的是什么 |
|------|----------|
| `ledger` | 上游重构把注入点所在的函数、字段挪走了，合并在文本上成功但定制悄悄失效 |
| `mirrors` | 必须逐字一致的两份文件（如 `Dockerfile.dockerignore` 与 `.cn` 副本）走散 |
| `deps` | 企业层 import 的上游符号被删除或改了签名——这种改动没有标记、没有 diff，别的检查都抓不到 |
| `drift` | 有 `[staffos]` 标记但没登记台账的改动 |
| `diff`（带 `--base`） | 与上游基线相比的每个差异文件，都必须落在台账或企业命名空间里——连没打标记的改动也能抓到 |

做法示例见 [merge-dify-1.18.0.md](merge-dify-1.18.0.md)：核对通过（168 个注入点、82 个上游符号、2 组镜像），
同时如实记录**验证限制**——例如当时全仓 `vp run -w check` 的 lint 阶段仍有 212 个错误未清，没有用扩大抑制基线来掩盖。

---

## 6. E2E 与集成测试

单元测试证明「一个函数对」，E2E 证明「用户从页面上做的一件事从头到尾都对」。仓库里在单元测试之上还有**六层**更贴近真实运行的测试，
各自依赖的环境、触发方式和在本 fork 中的状态差别很大，单独成节说明。

### 6.1 测试分层

```mermaid
flowchart TB
    L6["⑥ 部署环境验收<br/>迁移验收 · 托管智能体 smoke · 沙箱网关 smoke<br/>真实部署 / 真实 Docker"]:::manual
    L5["⑤ 外部运行时 E2E<br/>真实模型 · 真实插件市场 · Agent 后端<br/>Chromium · 120 分钟"]:::inactive
    L4["④ 全栈浏览器 E2E<br/>Cucumber + Playwright<br/>生产构建 Web + 中间件 + API · Chromium 3 片 + WebKit 冒烟"]:::inactive
    L3["③ 中间件 / 容器集成<br/>pytest --start-middleware · testcontainers<br/>Go 运行时集成测试 · VDB 冒烟"]:::inactive
    L2["② 契约测试<br/>api/tests/e2e_tests/contracts<br/>随单元测试一起跑"]:::inactive
    L1["① 单元 / 组件测试<br/>pytest · Vitest unit · Vitest browser"]:::inactive
    L0["⓪ 静态校验<br/>Gherkin 绑定 dry-run · E2E 运行器自测"]:::inactive

    L0 --> L1 --> L2 --> L3 --> L4 --> L5 --> L6

    M1["手动触发<br/>无障碍 WCAG 扫描 · CLI E2E · CLI 冒烟"]:::manual
    M1 -.-> L4

    classDef manual fill:#ffedd5,stroke:#ea580c,color:#7c2d12
    classDef inactive fill:#f3f4f6,stroke:#9ca3af,color:#4b5563,stroke-dasharray:5 4
```

越往上越接近真实使用、越慢、依赖越多。⓪ 到 ④ 由 PR 触发，因为本 fork 直推 `main`，在企业代码上一层都没跑过；⑤ 由 push `main` 触发，
能否运行取决于 Depot 和模型凭据，需核实（以上均为灰色虚线）。⑥ 和手动触发的几项只能人工执行（橙色）。

| 层 | 内容 | 规模 | 触发 | 执行方式 | 本 fork 中 |
|----|------|------|------|---------|-----------|
| ⓪ 静态校验 | `check:scenarios` 对所有未 `@skip` 场景做 Cucumber dry-run，只验证步骤绑定；`e2e/tests/` 下 13 个测试校验运行器、清理、种子、SSE 适配器等 E2E 基础设施本身 | — | PR（随全栈 E2E 的构建 job） | 自动 | 未触发 |
| ② 契约测试 | `api/tests/e2e_tests/contracts`：接口请求与响应结构 | 84 个测试文件 | PR 改 `api/` | 自动 | 未触发 |
| ③ 中间件 / 容器集成 | API Integration Tests：起中间件后跑 `middleware/workflow`、`middleware/tools` 和 `containers`（testcontainers）；Sandbox Runtime 的 Go 集成测试先构建并启动运行时；VDB 冒烟 | `containers` 216 个测试文件 | PR 改对应路径 | 自动 | 未触发 |
| ④ 全栈浏览器 E2E | Core 构建 job 先做 ⓪ 并打包生产 Web；Chromium Full 分 3 片跑全部确定性场景；WebKit 只跑 `@browser-smoke` | 47 个 `.feature`、约 115 个场景 | PR 改 `api/`、`web/`、`e2e/`、`packages/` 等 | 自动 | 未触发 |
| ⑤ 外部运行时 E2E | `e2e:post-merge`：带 `@external-model` / `@external-tool` 的场景调用真实模型和插件市场，需要模型凭据密钥 | `@external-model` 标注 12 处 | push `main` 且改了 Agent v2 相关路径；也可手动触发 | 自动 | 依赖密钥与 Depot，需核实 |
| 手动触发 | `accessibility-e2e.yml`：按页面做 WCAG A / AA 自动扫描；`cli-e2e.yml` / `cli-smoke.yml`：CLI 对指定版本的 EE / CE 实例跑端到端 | 15 个无障碍场景 | `workflow_dispatch` | 手动 | 可用，需手动发起 |
| ⑥ 部署环境验收 | `scripts/staffos/migration_acceptance.py`：在测试部署中建隔离工作空间，跑真实 Celery 迁移和 Service API 调用；`scripts/smoke_managed_agents.sh`：对真实部署跑托管智能体，含预算超限等失败路径；`staffos-sandbox-gateway/scripts/smoke.sh`：真实 Docker 下验证网关、代理与休眠唤醒 | 3 个脚本 | 部署测试环境后 | 手动 | **企业功能唯一的端到端验证** |

### 6.2 全栈 E2E 的设计要点

`e2e/AGENTS.md` 里有一套很完整的约定，值得在任何项目里照搬：

| 约定 | 做法 | 防的是什么 |
|------|------|----------|
| 运行器独占生命周期 | `scripts/run-cucumber.ts` 是唯一的编排者：重置、起中间件和服务、种子、跑场景、拆除都归它；CI 的 YAML 不复刻这些步骤 | 本地与 CI 两套启动逻辑走散 |
| 空跑即失败 | 除了 Cucumber 的退出码，还要求至少出现一个 `testCaseStarted`，标签写错导致「一个场景都没选中」也会失败 | 静默的假绿 |
| 默认确定性 | 默认标签排除 `@axe`、`@prepared`、`@external-model`、`@external-tool`、`@cloud-catalog-runtime`，外部依赖必须显式选入 | PR 门禁被第三方服务的抖动拖垮 |
| 标签即依赖声明 | `@agent-backend-runtime`、`@prepared` 等标签说明场景需要什么服务；缺服务时报错，不允许静默跳过 | 「看起来跑了，实际没测到」 |
| `@skip` 只能临时用 | 产品行为恢复后立即去掉，不用于长期或按环境屏蔽；也不用「场景数基线」「跳过白名单」替代退出码 | 被跳过的场景越积越多 |
| 浏览器执行被测动作 | API 只用于准备数据、轮询持久化结果和清理，不能替代 `When` 那一步的用户操作 | E2E 退化成接口测试 |
| 契约校验不关 | API 调用走生成的 oRPC 客户端并开启请求、响应校验；校验失败视为契约错误，回到后端 schema 修，不加兜底 schema | 前后端契约漂移被 E2E 掩盖 |
| 场景自带资源、后进先出清理 | 资源名带 `E2E` 前缀；子资源先删；清理失败附到报告里，不吞掉 | 用例互相污染、残留数据 |
| 不用固定等待 | 用定位器断言或持久化轮询判断业务就绪，不写 `sleep` | 慢环境下的随机失败 |
| 断言用户可见的结果 | 持久化要刷新后断言恢复；发布要区分草稿和访客看到的已发布版本；执行要断言具体输出而不只是状态成功 | 「保存成功」但刷新就丢 |
| 失败留证据 | 截图、HTML 快照、Cucumber 报告、前后端启动日志按 lane 上传 | 失败无法复现 |
| 构建产物复用 | 一个 job 打包生产 Web，3 个分片下载复用 | 每个分片重复构建 |
| CI 专属的验证不在本地硬跑 | 只能在 CI 验证时，本地只做静态检查，以 CI 报告为运行证据 | 本地起一堆服务、结果还不可信 |

### 6.3 企业定制的 E2E 覆盖

- **全栈 E2E 里没有一个企业场景。** 47 个 `.feature` 文件里找不到任何企业功能（审计日志、调用日志、StaffOS Platform登录、数据分域、资源迁移等）。
  E2E 环境也不设置 `ENTERPRISE_MODE`，而企业开关全部默认关闭，所以上游 E2E 实际验证的是「企业层关闭时上游行为没被破坏」——
  这本身有价值，但企业功能开启后的行为没有任何浏览器级覆盖。
- **企业功能的端到端验证全部是手动脚本**，且都要连真实部署或真实 Docker（第 ⑥ 层），没有接进任何 workflow。
- **单元与组件层有覆盖**：`api/tests/unit_tests/staffos/` 52 个测试文件、`web/staffos/` 39 个测试文件，会随 API Tests、Web Tests 运行——前提是走 PR。

---

## 7. 自动 / 手动 汇总矩阵

| 阶段 | 措施 | 执行方式 | 触发条件 | 失败是否阻断 | 本 fork 是否生效 |
|------|------|---------|---------|------------|---------------|
| 编码前 | 分层 `AGENTS.md` 与架构文档 | 🟧 手动 | 开始改代码前 | — | ✅ |
| 编码前 | 企业定制约束（只追加、标记、登记台账） | 🟧 手动 | 改上游文件前 | — | ✅ 靠自觉 |
| 编码前 | Agent Skills | 🟧 按需 | Agent 判断任务匹配 | — | ✅ |
| 编码前 | `.editorconfig` / 依赖锁 | 🟩 自动 | 编辑器 / 安装依赖 | — | ✅ |
| 提交前 | pre-commit `vp staged`（格式化 + 可修复 lint） | 🟩 自动 | `git commit` | 是（可 `--no-verify` 绕过） | ⚠️ 须先 `pnpm install` 安装钩子 |
| 提交前 | `make lint` / `make type-check` / `make test` | 🟧 手动 | 开发者运行 | — | ✅ |
| 提交前 | `vp run -w check` / 定向 Vitest | 🟧 手动 | 开发者运行 | — | ✅ |
| 提交前 | `staffos_verify.py` | 🟧 手动 | 改了上游文件后 | — | ✅ 仅手动 |
| 提交前 | 沙箱网关 `make test` / `lint` | 🟧 手动 | 改了网关后 | — | ✅ 仅手动 |
| CI | Main CI 9 个必需检查（测试 + Style Check） | 🟩 自动 | PR 指向 `main` / merge queue | 是 | ❌ 直推 `main`，未触发 |
| CI | PR 标题语义检查、图片优化、镜像试构建 | 🟩 自动 | PR | 是 | ❌ 同上 |
| CI | Pyrefly 差异与类型覆盖率评论 | 🟩 自动 | 改 `api/**/*.py` 的 PR | 否 | ❌ 同上 |
| CI | Codecov 覆盖率门槛 | 🟩 自动 | 测试上传覆盖率 | 是 | ❌ 同上，且需 `CODECOV_TOKEN` |
| CI | autofix | 🟩 自动 | PR 指向 `main` | — | ❌ 仅 `langgenius/dify` |
| CI | CODEOWNERS / RADAR 评审 | 🟩 指派 + 🟧 评审 | PR | 视分支保护 | ❌ 名单是上游维护者 |
| CI | 全栈浏览器 E2E（Chromium 3 片 + WebKit 冒烟）、API 容器集成测试 | 🟩 自动 | PR 改 `api/`、`web/`、`e2e/` 等 | 是 | ❌ 直推 `main`，未触发；且无企业场景 |
| 手动 | 无障碍 WCAG 扫描、CLI E2E 与冒烟 | 🟧 手动 | `workflow_dispatch` | — | ✅ 需手动发起 |
| 合并后 | 镜像构建、主干 E2E、i18n 同步 | 🟩 自动 | push `main` | — | ⚠️ 依赖 Depot 与密钥，需核实 |
| 合并后 | VDB 全量、Dependabot、stale | 🟩 自动 | 定时 | — | ⚠️ Dependabot 生效；VDB 全量与 stale 跑在 Depot 上，需核实 |
| 合并后 | 上游合并核对 `staffos_verify --base` + 合并记录 | 🟧 手动 | 每次合并上游 | — | ✅ |
| 合并后 | 迁移验收、沙箱网关 smoke、上线验证清单 | 🟧 手动 | 部署测试环境后 | — | ✅ |

---

## 8. 本 fork 的落地现状与缺口

以下每条都附了核对方法，结论截至 2026-12-02。仓库里看不到的 GitHub 设置（分支保护、Actions 运行记录、密钥）
标为「需核实」，请到 GitHub 仓库设置页确认。

1. **企业代码没有经过 PR 门禁。** `main` 自 `1.20.0` 以来的 226 个一级提交里没有一个合并 PR，提交标题也都不带 PR 号，
   说明是直接推送。所以第 4 节的检查，以及 PR 级工作流，对这些提交都**没有运行**。本地钩子又只管格式化，
   实际上类型检查、测试、导入边界、守卫脚本全靠开发者自觉手动跑。
   核对：`git log --first-parent --oneline origin/1.20.0..origin/main`。
2. **`staffos_verify.py` 不在 CI 里。** 脚本文档写着「Run after every upstream merge, and in CI」，但 `.github/` 下没有任何地方调用它。
   核对：`grep -rn staffos .github/` 为空。
3. **沙箱网关（Go）没有 CI。** `staffos-sandbox-gateway/` 的 14 个测试文件和 `go vet` 只能手动跑；`main-ci` 的路径分类里也没有这个目录。
4. **CI 依赖外部账号。** 包括定时任务在内，所有 workflow 都跑在 `depot-ubuntu-24.04*` 上，镜像推送用的是上游的 Docker Hub 凭据，覆盖率要 `CODECOV_TOKEN`。
   本 fork 的组织若没有绑定 Depot，这些任务会一直排队。**需核实**。
5. **autofix 永远不跑**：`if: github.repository == 'langgenius/dify'`。
6. **评审配置是上游的。** CODEOWNERS 指向上游维护者，PR 模板链接到上游贡献指南；在本 fork 里起不到指派评审人的作用。
7. **Dependabot 有两条无效配置。** 默认分支是 `main`，主配置正常生效（远端已有 `dependabot/uv/api/*` 分支）；
   但 `.github/dependabot.yml` 里还有两条指向 `lts/1.13.x`，本 fork 没有这个分支，这两条不会生效。
8. **本机钩子可能没装。** 编写本文时所用的克隆里 `core.hooksPath` 为空、也没有 `node_modules`，即 pre-commit 钩子未生效。
   每个开发者需要自查。
9. **存量 lint 债务。** 1.18.0 合并记录写明全仓 lint 仍有 212 个错误，主要来自企业对话框样式与新规则冲突、
   企业接口尚无生成契约。1.20.0 合并后的状态未见记录。
10. **以「冻结存量、禁止增量」为主的策略**：`oxlint-suppressions.json` 约 1,092 个文件、`api/pyrefly-local-excludes.txt` 19 项、
    8 个「不得新增」守卫。这套策略只有在 CI 按 PR 基线比较时才有效；直推模式下基线比较根本没有发生。
11. **企业功能没有自动化的端到端测试。** 全栈 E2E 不含企业场景、也不开 `ENTERPRISE_MODE`；企业功能的端到端验证只有第 6.1 节第 ⑥ 层的 3 个手动脚本。
    核对：`grep -rli "staffos\|ENTERPRISE_MODE" e2e/` 为空。

---

## 9. 改进建议

按收益从高到低：

1. **在 `main` 上开启分支保护并改走 PR。** 把 `main-ci` 的 9 个 finalizer 和 `Validate PR title` 设为必需检查。
   这是一步就能让第 4 节全部生效的改动——前提是先解决第 3 条。
2. **确认 CI 能跑起来。** 要么给组织绑定 Depot，要么把 `runs-on` 换成 `ubuntu-24.04`（会触及上游 workflow，
   需要登记注入点；或者另写一份企业 workflow）。去掉或替换上游 Docker Hub 推送。
3. **新增一个企业自有 workflow**（例如 `.github/workflows/staffos-checks.yml`，不碰上游文件）：
   - `python scripts/staffos_verify.py`（不带 `--base`，PR 级即可跑）；
   - `staffos-sandbox-gateway` 的 `go vet` 与 `go test`。
4. **清理 Dependabot 配置**：删掉指向 `lts/1.13.x` 的两条，确认每周升级 PR 有人处理。
5. **给企业功能补 E2E。** 在 `e2e/features/` 下新建企业目录（企业命名空间，不计入冲突面），加一个 `@enterprise` 标签和
   以 `ENTERPRISE_MODE=true` 启动的 CI lane；先覆盖审计日志、调用日志、资源迁移各一条主路径。沿用第 6.2 节的约定，
   并把第 ⑥ 层手动脚本里不依赖真实部署的部分（如迁移验收的检查项）迁进来。
6. **CODEOWNERS 换成本团队成员**，至少覆盖 `api/staffos/`、`web/staffos/`、`docs/staffos/`、`docker/`。
7. **在 PR 落地之前**，至少约定提交前必跑：`make lint && make type-check`、相关目录的定向测试、
   改了上游文件时跑 `staffos_verify.py`；并确保每台开发机都执行过 `pnpm install` 装上钩子。

---

## 10. 常用命令速查

```bash
# 安装依赖并启用 pre-commit 钩子
pnpm install
git config core.hooksPath           # 非空即已安装钩子

# 后端
make lint                           # 会改文件
make type-check
make test TARGET_TESTS=./api/tests/unit_tests/staffos

# 前端
vp run -w check                     # 或 check:fix
vp run -r type-check
pnpm -C web exec vp test run --project unit staffos

# dify-agent 与沙箱网关
make -C dify-agent check typecheck
make -C staffos-sandbox-gateway test lint

# E2E（从仓库根目录，一次只跑一个 e2e 进程）
pnpm -C e2e e2e:install             # 首次安装浏览器
pnpm -C e2e check:scenarios         # 只校验步骤绑定，不起服务
pnpm -C e2e e2e:full -- --tags @smoke

# 企业定制核对
python scripts/staffos_verify.py
python scripts/staffos_verify.py --base 1.20.0     # 合并上游后，以上游版本分支为基线
```
