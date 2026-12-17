# 企业品牌资源

素材放在 **`web/public/staffos/`**，而不是覆盖上游的 `web/public/logo/`——
独立目录意味着不修改任何上游文件，合并上游时零冲突。

资源通过后端 branding 配置引用，变量见 `docker/envs/staffos.env.example`。

## 品牌名

| 名称 | 值 | 落在哪里 |
|------|-----|---------|
| 中文名 | **智能体平台** | `STAFFOS_BRANDING_APPLICATION_TITLE`（控制台标题、浏览器标签页）；`BRAND_NAME_ZH_HANS`（zh-Hans 译文中的品牌词） |
| 英文名 | **AgentStudio** | `BRAND_NAME`（zh-Hans 以外全部语言的译文品牌词） |

两处机制不同，别混为一谈：

- `STAFFOS_BRANDING_APPLICATION_TITLE` 由后端下发，**单值、不分语言**——
  前端拿到什么就显示什么。所以中英文只能选一个，当前取中文名，
  因为它出现在控制台左上角与浏览器标签页（`页面名 - 智能体平台`），周围全是中文。
- `BRAND_NAME` / `BRAND_NAME_ZH_HANS` 走 i18n overlay，**分语言**——
  译文里的品牌词嵌在句子中间（`了解 Dify`、`Learn more about Dify`），
  哪个名字读得通由句子决定。

**zh-Hant 有意不映射**：它需要自己的繁体写法（`智能體平台`），
把简体字塞进繁体译文比直接用英文名更糟，所以它回落到 `BRAND_NAME`。
若将来要交付繁体版本，在 `web/staffos/i18n-overlay/index.ts` 的 `localisedBrand` 中加一行即可。

## 需要提供的素材

| 文件 | 用途 | 当前素材 | 状态 |
|------|------|---------|------|
| `logo.svg` | 横版图的生成输入；导航栏的备选 | 方形徽标，`viewBox 0 0 32 32` | 已提供（当前未被引用） |
| `logo-login.svg` | 登录页 / 设备授权页 Logo | StaffOS 门户徽标 +「智能体平台」字标，`viewBox 0 0 131.000 28.000` | 已生成 |
| `logo-mark.svg` | 图标栅格化的输入 | **上色后**的纯徽标，源自 StaffOS 门户，viewBox 同 `logo.svg` | 已提供（生成，见下）|
| `favicon.ico` | 浏览器标签图标 | 16 / 32 / 48 三尺寸，内嵌 PNG | 已提供（生成，见下）|
| `icon-192x192.png` | 标签页 link、PWA | 192×192，透明底 | 已提供（生成）|
| `icon-512x512.png` | PWA 安装图标 | 512×512，透明底 | 已提供（生成）|
| `icon-maskable-512x512.png` | PWA maskable | 512×512，暖白底，徽标占 56% | 已提供（生成）|
| `apple-touch-icon.png` | iOS 主屏图标 | 180×180，暖白底（iOS 不认透明）| 已提供（生成）|
| `manifest.json` | PWA 清单 | 指向上面三个 PNG | 已提供（生成）|
| `app-icon-workflow.svg` | 新建应用的默认头像 | 48×48，浅绿底 + 工作流字形 | 已提供（生成，见下） |
| `agent-icon-robot.svg` | 新建智能体的默认头像 | 48×48，浅绿底 + 机器人字形 | 已提供（生成，见下） |

**导航栏与登录页都指向 `logo-login.svg`**，因此品牌名在控制台左上角和登录页都会出现。
`logo.svg`（纯徽标）当前没有任何 env 指向它，但**必须保留**：它是横版图的生成输入，
也是导航栏空间变紧时的退路——把 `STAFFOS_BRANDING_WORKSPACE_LOGO` 改回指向它即可，不动代码。

导航栏放得下是量过的：侧边栏内宽 240px，Logo 行左内边距 16、右 8，
右侧搜索按钮约 64px，留给 Logo 约 152px；横版图在 22px 高时宽约 102px，还余约 50px。

### 两个默认头像

上游给新建的应用发 🤖、给新建的智能体发 🧸，都是占位符。导航改版之后「应用中心」列的是
工作流、「智能体」列的是智能体，所以这两个默认值换成了对应的字形。

字形不是新画的：工作流用的是上游 `custom-vender` 里 `integrations-workflow-as-tool` 那枚
（集成列表里「工作流作为工具」用的同一个），机器人是 remixicon 的 `robot-2-line`——正因为
不是新画的，换上游版本时它们会跟着上游一起走，不会变成两张越来越旧的图。

底色 `#eaf3ee`、字形 `#0f4d3a`，取自皮肤调色板里的 `components-icon-bg-blue-soft` 与
`text-accent`。**颜色必须写死在 SVG 里**：头像是通过 `<img>` 加载的，CSS 变量进不去；
`icon_background` 那一列也用不上，`link` 类型的图标不走背景色分支。

两个文件由 `scripts/staffos/make_entity_icons.mjs` 从图标集生成，改尺寸或配色时重跑
（在 `web/` 下执行，图标包是 `web/` 的依赖）：

```bash
node ../scripts/staffos/make_entity_icons.mjs
```

上游若把某个字形改名，脚本会直接报错而不是写出一张空图。

### 登录页横版 Logo 是怎么做出来的

生成脚本：[`scripts/staffos/make_login_logo.py`](../../scripts/staffos/make_login_logo.py)
（改名字、改字号、改配色后重跑即可，不需要设计工具）。

```bash
python scripts/staffos/make_login_logo.py web/public/staffos/logo.svg web/public/staffos/logo-login.svg
```

三个不那么显然的决定：

1. **文字转成了轮廓（path），不是 `<text>`。** 上游 branding 分支用 `<img>` 渲染 Logo，
   而 `<img>` 里的 SVG **加载不了 webfont**。若留 `<text>`，字体会退化成访问者机器上恰好有的那一款，
   宽度随之改变、与 viewBox 对不上——结果不是字被裁掉就是右边空一块。转轮廓后与字体环境彻底无关。
2. **字体用 Noto Sans SC（SIL OFL），不是系统的微软雅黑。** OFL 明确允许再分发派生轮廓，
   系统 UI 字体的 EULA 一般不允许。字重取 600。
3. **字标配色随系统深浅色切换**，写在 SVG 内的 `@media (prefers-color-scheme: dark)` 里
   （`<img>` 中的 SVG 支持媒体查询，不支持脚本）。
   ⚠️ **但 `prefers-color-scheme` 跟随操作系统，不是 Dify 的应用内主题开关**——
   两者不一致时（系统浅色 + 应用深色）走的是浅色分支。
   所以基础色特意选了 `#2F6AD9` 这个深浅背景上都读得出的蓝，
   深色分支再换成近白 `#EDF2FF`；这样"不一致"的情况只是不够理想，而不是看不见。

版式：徽标高 28、字号 18、间距 11，字标墨迹高度约为徽标高的 0.61——
在 28px 实际渲染下总宽 130px。竖向按**真实墨迹包围盒**居中，
不是按字体的 em 框：CJK em 框给降部留的空间这五个字根本用不到，按 em 框对齐会整体偏上。

### 浏览器 chrome 那一套（生成）

标签页图标、PWA 安装图标、iOS 主屏图标由一个脚本一次产出：

```bash
cd web
python ../scripts/staffos/make_login_logo.py public/staffos/logo.svg public/staffos/logo-login.svg
node ../scripts/staffos/make_app_icons.mjs
```

**顺序不能反。** 第一条脚本除了合成横版锁定组合，还顺带写出 `logo-mark.svg`——
把徽标按 `MARK_TINT` 上色后的版本。第二条脚本栅格化的是它，不是原版 `logo.svg`：
原版是藏青+金，页面上到处是墨绿，直接拿原版渲染会让标签页里蹲一个藏青盾牌。
色表只在 `make_login_logo.py` 里有一份，抄进第二个脚本迟早两边不一致。

`favicon.ico` 含 16 / 32 / 48 三个尺寸（内嵌 PNG，Vista 起支持）。浏览器按场景挑：
16 给标签页，32 给书签栏与任务切换，48 给 Windows 固定快捷方式。

maskable 那张按规范把徽标收在中间 56%——平台可以把图标裁成任意形状，最窄到中间 80% 的内切圆，
盾牌的两个上角正好落在会被裁掉的地方。apple-touch-icon 给了暖白底，因为 iOS 不认透明，会填黑。

Windows 磁贴（`browserconfig.xml`）**不做企业版**：那个文件里全是 Dify 图标，
而磁贴在任何还在用的浏览器上都已经没有了。企业构建下指向它的两个 meta 直接不渲染。

### 素材已核对的几点

- **无外部引用、无 `<script>`**——可以安全地作为 `<img src>` 使用（上游 branding 分支就是这么渲染的）。
- **没有 `width` / `height` 属性，只有 `viewBox`**。这是对的：上游给的样式是
  `h-5.5 w-auto object-contain`（导航）与 `h-7 w-auto`（登录页），高度定死、宽度自适应，
  只有按 viewBox 比例缩放才不会变形。
- **接近正方形**（宽高比 0.965），而上游 Dify 的 Logo 是横版字标。
  这也是为什么导航栏最终没用它：上游 Dify 在左上角那个位置放的是横版**字标**，
  文字是画在图里的（`application_title` 在那里只用作 `aria-label`，不显示），
  换成纯徽标就会**丢掉品牌文字**。现在两处都指向横版组合，文字得以保留。

## 深色模式

上游 `DifyLogo` 组件对暗色主题使用 `brightness-0 invert` 滤镜把 Logo 反色。
**branding 走的是 `<img>` 直接渲染，不套用该滤镜。**

⚠️ **当前素材正好落在这个坑上**：它的主体是深蓝渐变
（`#0b1c5b` → `#4381e7` → `#13286e`），暗色主题背景本身也是深色，
最深的那几段会糊在背景里；只有青色（`#00f8e1`）与浅金（`#f9efd1`）的部分还能看清。
上线前应在深色主题下实际看一眼再决定要不要处理。

因此若企业 Logo 为深色，在暗色主题下会看不清——两种处理：

1. 提供本身在深浅背景都可读的 Logo（推荐，单文件即可）
2. 或提供随主题切换的 SVG（在 SVG 内用 `@media (prefers-color-scheme: dark)` 定义配色）

## basePath 注意事项

若部署时设置了 `NEXT_PUBLIC_BASE_PATH`，branding 的地址**不会自动加上该前缀**
（上游 `DifyLogo` 会加，branding 分支不会）。此时 env 中需填写含前缀的完整路径，例如：

```
STAFFOS_BRANDING_WORKSPACE_LOGO=/dify/staffos/logo.svg
```

登录页与导航栏的**兜底**标识也不受这条约束：它由 web 容器自己拼（`basePath` 已经加上）。
兜底与 env 是两条路径，见下节。

两个默认头像同样不受约束：它们的地址在创建应用/智能体时由前端拼好（`basePath` 已经加上），
存进数据库的就是可以直接用的 URL。**代价是搬迁 `basePath` 会让搬迁之前建的头像失效**——
它们是可以改的，用户重新选一个即可；换来的是三处画 `link` 图标的地方（应用卡片、智能体卡片、
智能体表单）用同一个值，不会因为谁来画而显示得不一样。

## 后端没配 branding 时会发生什么

`STAFFOS_BRANDING_*` 装的是**取值**，`ENTERPRISE_MODE` 推导不出取值，只能逐个填给 api 服务。
于是有一种组合：web 容器按企业版构建、api 服务没拿到这几个值——皮肤、导航、文案都是企业的，
正中间一个 Dify Logo 加一行 LangGenius 版权。

登录页与导航栏两处因此有兜底：`ENTERPRISE_MODE` 开启时，若后端没下发 Logo，
就画镜像里自带的 `web/public/staffos/logo-login.svg`（`web/staffos/branding.ts`）。
**后端下发的仍然优先**，按租户换标识的部署照旧生效。

兜底只覆盖这两处，不是 env 的替代品：

| | 兜底能给 | 只有 env 能给 |
|---|---|---|
| 登录页 Logo | ✓ | 换成别的图 |
| 导航栏 Logo | ✓ | 换成别的图 |
| 浏览器标签页标题 | ✓（「智能体平台」）| 换成别的名字 |
| 标签页图标 / PWA / iOS 主屏 | ✓ | 换成别的图 |
| WebApp 侧的标识 | ✗ | 全套 `STAFFOS_BRANDING_*` |

控制台这一侧兜底是齐的。**WebApp（分享出去的应用页）不在兜底范围内**——那些页面读的是
同一份 `SystemFeatures.branding`，但走的是另一套组件，没有加兜底。要让分享页也换标识，
仍然只有填 `STAFFOS_BRANDING_*` 这一条路。

兜底里的产品名和 Logo 是**写死在这份构建里**的（`web/staffos/branding.ts`，与
`logo-login.svg` 里画的字标同一个名字）。要改成别的名字或别的图，就得填 env——
兜底解决的是「配漏了不至于露出 Dify」，不是「不用配」。
