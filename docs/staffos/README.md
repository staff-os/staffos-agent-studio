# StaffOS 定制文档

本目录是企业定制的全部文档，**上游永不写入这里**——放独立目录而不是散在 `docs/` 下，
是为了让合并上游时这些文件永远不会产生冲突，也让 `scripts/staffos_verify.py`
能用一个前缀把它们整体排除在漂移检查之外。

新增定制文档一律放本目录，并在下表登记。

| 文档 | 内容 | 什么时候看 |
|------|------|-----------|
| [injection-points.md](injection-points.md) | **注入点台账**：对上游文件的全部改动、上游依赖符号、验证方式 | 每次合并上游前后；新增任何上游改动前 |
| [staffos-platform-integration.md](staffos-platform-integration.md) | **StaffOS Platform 单点与门户集成**：`STAFFOS_SID` + `/auth/me` 单点鉴权、工作空间角色与资源授权复用、`/.well-known/staffos-manifest.yaml` 与 Nacos 2.5 自动发现、Nginx `StripPrefix=2` 适配、同源 Bridge 与 Compose 覆盖编排 | 对接 `staffos-platform` 门户部署或排查单点/路由/授权问题时 |
| [outbound-audit.md](outbound-audit.md) | **外呼与外部内容审计**：哪些代码会主动往公网发包、哪些界面入口指向打不开的地方，逐条附源码位置 | 上线前过一遍；每次升级后复查 |
| [data-scoping.md](data-scoping.md) | **数据分域**：普通成员只看得见自己的应用与智能体——开关（默认关闭，且不随总开关打开）、规则、收紧了哪些面、刻意没收紧哪些面、已知残留 | 配置权限时；有人问「为什么看不到同事的智能体」时 |
| [platform-hardening.md](platform-hardening.md) | **平台加固**：插件安装权限默认收回到管理员、插件包验签与企业自签名、对话与运行日志 180 天留存、文件签名链接 1 天有效期——各自的风险、取值依据、代价与升级部署怎么补 | 部署和升级时；有人问「为什么装不了插件」「历史链接打不开」「老对话没了」时 |
| [webapp-access-control.md](webapp-access-control.md) | **应用发布页访问控制**：StaffOS Platform下发布页按门户会话把关——任何人 / 门户登录用户（默认）/ 指定人员与组织三种模式、每次请求现查、升级须知、未覆盖的面 | 部署或升级StaffOS Platform时；有人问「分享链接打不开了」「外部站点嵌入的应用要登录」时 |
| [resource-migration.md](resource-migration.md) | **资源迁移**：应用/智能体/技能的级联导出与导入——包格式、依赖闭包、匹配顺序（血缘/同 id/同名）与覆盖策略、自动备份与回退、任务与日志、接口、已知限制 | 在环境之间搬资源时；导入结果和预期不符时；升级上游后迁移报错时 |
| [audit-log.md](audit-log.md) | **操作审计日志**：控制台变更、登录与退出、被拦截的发布页访问——记什么与刻意不记什么、谁能看、开关与 180 天留存下限、页面与导出、接口、已知限制 | 部署或升级时；有人问「谁改了这个应用」「谁一直在试密码」时；等保或内审取证时 |
| [invocation-log.md](invocation-log.md) | **调用日志与可观测数据外送**：所有应用的每一次运行（对话、工作流、托管智能体）一张表——来源与状态怎么归一、发布页访客怎么对上门户用户、页面与导出、接口；以及打开上游企业遥测、按 OTLP 推到客户采集器的变量与原理、已知限制 | 部署或升级时；有人问「今天哪些调用失败了」「这个人都用了哪些应用」时；对接客户观测平台时 |
| [ops-overview.md](ops-overview.md) | **运行总览**：给管理员的全局运维页——小时桶汇总与实时快照两条路、统一运行口径（谁的运行记给谁、什么不算）、告警规则与记录（认领、静默、恢复）、邮件通知、停止卡住的运行、模型用量、组件探活、接口与已知限制 | 有人问「这个数怎么算的」「为什么没收到告警邮件」时；改告警规则或加探活组件前 |
| [branding-assets.md](branding-assets.md) | 品牌素材规格、深色模式与 `basePath` 注意事项 | 提供或更换 Logo / favicon 时 |
| [arm-offline-deployment-guide.md](arm-offline-deployment-guide.md) | ARM 离线部署：镜像准备、依赖预装与断网环境下的已知限制 | 在 ARM 或无外网的机房部署时 |
| [sandbox-gateway-design.md](sandbox-gateway-design.md) | **独立沙箱容器**：每个 Binding 一个沙箱容器的网关设计——上游 Enterprise Gateway 契约（实测自 `enterprise.py`）、容器编排、生命周期与安全边界、Home 快照、孤儿回收的反向确认通道。**已实现**（`staffos-sandbox-gateway/`） | 讨论 Agent 执行环境隔离时；改网关或排查沙箱问题前 |
| [skill-market-integration.md](skill-market-integration.md) | **技能市场（集成 SkillHub）**：两边技能体系与格式兼容性对照、三种集成方式取舍、推荐方案（用户会话经网关透传、市场连接器、来源表、安装与更新流程、前端入口、StaffOS 部署配置）、风险与分期。**一期、二期已实现**（安装、检查更新、一键更新；开关 `STAFFOS_SKILL_MARKET_ENABLED`，需要接入支持 StaffOS 会话的 SkillHub 路由），三期未做 | 开启或排查技能市场时；做 SkillHub 部署栈或反向发布前 |
| [agent-evals-tracing-boundaries.md](agent-evals-tracing-boundaries.md) | **Agent 评测、追踪与执行边界**：交互式创建、Tracing、评测、执行边界四块的现状测绘（Agent 内部 span 默认不采集且依赖外部 provider、Agent 侧无评测、运行时逐次工具调用无判定点）；以「轨迹」为主线的闭环设计——本地轨迹与查看器、基于托管会话的评测执行与 pass^k / 配对回退口径、运行时工具策略与可配资源上限、build 模式内评测与发布闸门；分期与改动面。**P0 本地轨迹已实现**（见 agent-traces.md），P1–P3 未做；**P1 评测底座已被 agent-platform-roadmap.md §4.2 取代**（上游 1.20.0 自带评测） | 讨论 Agent 质量、排障能力或权限边界时；动手做评测或工具策略前 |
| [agent-platform-roadmap.md](agent-platform-roadmap.md) | **Agent 平台能力缺口与路线图**：对照现有能力测绘 11 个缺口（评测被版本闸门锁住、资源上限写死、无逐次工具判定与人在回路、间接提示注入不设防、运行进程内调度会丢、无跨模型兜底、无配额、记忆只有定义、IM 只用于人工输入、无子智能体、托管智能体定位未定）；按 P0–P3 排序的实施计划，每项的做法、改动面、开关、注入点预算与验收；附上游「仅企业版」闸门的分类。**P0 已实现**（见 agent-quality.md，出入记在各节「实现情况」），P1–P3 为设计稿 | 排下一阶段工作前；讨论某项能力该不该做、先做哪个时；合并上游后复核哪些缺口上游已经补上 |
| [agent-quality.md](agent-quality.md) | **智能体质量**：社区版打开上游评测（`STAFFOS_EVALUATION_ENABLED`）；重复运行（每条用例问 k 次、pass@k / pass^k、少于 30 条只给计数）、两次运行逐条配对列出退化、过程断言（必须调用 / 不得调用 / 工具调用上限）、按智能体存的用例集与从日志一键加入；评测流量不进调用日志与运营统计；每个智能体的运行限制（模型请求、工具调用、Token、时长，部署封顶）与同工具同参数的死循环守卫。**API 与 agent backend 须同版本升级** | 部署或升级时；有人问「这个智能体稳不稳」「改了提示词有没有弄坏别的」「为什么这一轮被停了」时 |
| [agent-traces.md](agent-traces.md) | **本地 Agent 执行轨迹**：不配外部追踪服务也能看每次模型请求与工具调用的树——开关与两个必须打开的上游开关、三个采集 hook 怎么接进上游、存什么（写入时汇总）、查看器（瀑布图、规则诊断、步骤详情）、入口与权限、按应用限时的内容窗口、轨迹与内容各自的保留期、已知限制 | 部署或升级时；有人问「这次 Agent 为什么慢 / 为什么失败 / 调了几次工具」时；排查看不到轨迹时 |
| [code-quality.md](code-quality.md) | **代码质量保障体系**：编码前、提交前、CI、合并后四个阶段的全部检查措施，各自是自动还是手动、在本 fork 是否真的生效；附流程图、汇总矩阵、现状缺口（企业提交直推 `main` 未经 CI、`staffos_verify.py` 与沙箱网关不在 CI 等）与改进建议 | 新人上手时；提交前不确定该跑哪些检查时；讨论开启分支保护或补 CI 时 |

## 定制的基本约束

1. **上游文件只能追加，不能改写既有逻辑**，且每一处都必须登记进
   [injection-points.md](injection-points.md)。台账长度是本 fork 的健康度指标。
2. 企业逻辑一律放企业命名空间（`api/staffos/`、`web/staffos/` 等），那里不计入冲突面。
3. 所有企业开关默认关闭——不配置时前后端行为与上游完全一致，上游测试也不受影响。
4. 部署基本只需要一个开关：`ENTERPRISE_MODE=true`（见 `docker/envs/staffos.env`）。
   它给每一项定制发企业值，逐项变量只在需要某一项反着来时才写。因此**「未设置」不等于
   「关闭」**——新增企业开关时不要给它 zod `.default()`，也不要在 entrypoint 里给它兜底值，
   否则总开关对这一项就失效了。解析逻辑：`web/staffos/enterprise-flags.ts`（前端）、
   `api/configs/staffos/StaffOSEnterpriseModeConfig`（后端）。
   **唯一的例外是 `STAFFOS_DATA_SCOPING_ENABLED`**：它改的是谁能看见什么，不是外观，
   隐含打开会让人以为数据丢了，所以必须显式写。见 [data-scoping.md](data-scoping.md)。

## 合并上游后必须执行

```bash
python scripts/staffos_verify.py --base vendor/1.x
```

它会核对台账里的每个锚点、每个上游依赖符号仍然存在，并确认没有未登记的改动。
详见 [injection-points.md](injection-points.md) 末尾一节。
