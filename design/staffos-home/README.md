# 总览页设计稿

`web/staffos/home/` 那一页的设计来源。已发布的画布：
<https://claude.ai/code/artifact/1e65faa4-1380-4c84-ae71-47218d7bdbfe>
（第一页「终稿」，第二页「备选草图」）

## 文件

| 文件                  | 是什么                                    |
| --------------------- | ----------------------------------------- |
| `Main.dc.html`        | 终稿。实现按它做，出入见下                |
| `Nav.dc.html`         | 左侧导航，被 `Main` 以 `<dc-import>` 引入 |
| `Spec.dc.html`        | 每一块的数据来源与接口，标注了哪些做不到  |
| `OptionA/B/C.dc.html` | 第一轮：面向系统管理员的资源与用量监控    |
| `OptionE/F.dc.html`   | 第二轮备选：面向业务用户                  |
| `canvas.json`         | 画布布局、分页、打开时落在哪一页          |

A/B/C 是被否掉的方向——资源与用量只对管理员有意义，摆在首页对业务用户是干扰。留着不是
存档癖：这批内容仍然值得做，只是该做成「设置 / 系统状态」里管理员可见的一页，而不是首页。

## 重新生成画布

画布本身（约 2.7MB，含编辑器）不入库，从上面这些源文件现生成：

```bash
node "<design skill 目录>/seed-canvas.mjs" \
  --template "<design skill 目录>/payload.template.html" \
  --out agent-studio-home-overview.html \
  --title "Agent Studio Home Overview" \
  --artboard Main.dc.html --artboard Nav.dc.html --artboard Spec.dc.html \
  --artboard OptionA.dc.html --artboard OptionB.dc.html --artboard OptionC.dc.html \
  --artboard OptionE.dc.html --artboard OptionF.dc.html \
  --canvas canvas.json
```

## 实现与设计稿的三处出入

- **「发布失败」待办没做**：发布是同步请求，失败不落库，没有表可查。要做得先在上游的发布
  路径上记录发布尝试。
- **「继续工作」卡片上的「有草稿」标记没做**：`RecentAppResponse` 里没有这个字段，需要上游
  在列表接口上补一个布尔值。
- **卡片改用了上游的 `explore/continue-work`**：预览态权限、RBAC 跳转、相对时间都是现成的，
  继承这些比对齐稿子的卡片样式更值。视觉上跟着企业皮肤 token 走。
