# Agent Sandbox 自定义依赖

Skill 中的 Python 脚本默认在运行时安装依赖（`uv run --with`、PEP 723 头、`pip install --user`）。
内网 / 离线部署时这些安装会失败，本目录用于**在构建 sandbox 镜像时把依赖烘焙进镜像**。

前提：镜像在**能访问外网（或内网镜像源）的构建机**上打包，再推送到内网仓库。

## 三种依赖清单

| 文件               | 作用                                   | 安装位置                                  |
| ------------------ | -------------------------------------- | ----------------------------------------- |
| `apt-packages.txt` | 系统级组件（字体、ffmpeg、poppler 等） | `/usr`，Landlock 只读可执行               |
| `requirements.txt` | Python 包，预装进系统 `site-packages`  | `/usr/local/lib/python3.13/site-packages` |
| `npm-packages.txt` | 全局 Node.js CLI                       | `/usr/local/lib/node_modules`             |

每行一个包，`#` 之后为注释。**建议固定版本号**，保证镜像可复现。

预装到系统 `site-packages` 后，skill 脚本用 `python3 script.py` 可直接 `import`，无需任何网络。

字体分两条链路：走系统字体的 LibreOffice / python-docx 用 `fonts-noto-cjk` 就够，而 reportlab
自己解析字体文件，只认 TrueType 轮廓，注册 Noto CJK 的 `.ttc` 会报
`postscript outlines are not supported`。生成中文 PDF 请用 `fonts-wqy-zenhei`
（`/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc`）。

注册之后还要把这个字体**铺到每一个用到的样式**上。`getSampleStyleSheet()` 把 `Code` 与
`Definition` 两个样式的 `fontName` 写死为 `Courier`，表格样式、bullet 字体与直接的
`canvas.setFont` 则默认 `Helvetica`——这些都是单字节内置字体，reportlab 遇到编不进去的汉字
既不报错也不告警，而是换成 ZapfDingbats 的 `n`（一个实心方块 ■）画上去。于是同一份 PDF 里
标题正常、正文（常见于用 `Preformatted` + `Code` 渲染的长文本块）整段方块。

脚本生成完 PDF 后自检一次：`pdffonts <file>` 的字体表里不应出现 ZapfDingbats，或者用
`pdftotext <file> -` 把文字抽回来搜一段中文。两个命令都由已装的 `poppler-utils` 提供。

## `wheelhouse/`：离线包仓库

放进 `wheelhouse/` 的 `.whl` / `.tar.gz` 会被复制到镜像的 `/opt/dify-agent-tools/wheelhouse`，
并通过 `PIP_FIND_LINKS` / `UV_FIND_LINKS` 全局生效。这样 agent 在运行时仍可执行
`uv run --with pandas` 或 `pip install --user pandas`，包直接从本地目录解析，不走网络。

这一层是给**没法提前预装到系统环境**的场景兜底：skill 脚本按上游约定写 PEP 723 头时，
uv 会创建独立虚拟环境，此时系统 `site-packages` 帮不上忙，wheelhouse 才能命中。

准备 wheel（从仓库根目录在有外网的机器上执行，注意与 sandbox 的 Python 3.13 / linux 平台对齐）：

```bash
pip download -r dify-agent-runtime/docker/extras/requirements.txt \
  -d dify-agent-runtime/docker/extras/wheelhouse \
  --python-version 3.13 --only-binary=:all: --platform manylinux2014_x86_64
```

`wheelhouse/` 内容不入库（见 `.gitignore`）。

## 构建

```bash
docker build -f dify-agent-runtime/docker/Dockerfile -t dify-agent-local-sandbox:custom dify-agent-runtime/
```

构建机本身也走内网源时，用构建参数指向内网镜像：

```bash
docker build -f dify-agent-runtime/docker/Dockerfile \
  --build-arg EXTRA_PIP_INDEX_URL=https://nexus.corp/repository/pypi/simple \
  --build-arg EXTRA_PIP_TRUSTED_HOST=nexus.corp \
  --build-arg EXTRA_NPM_REGISTRY=https://nexus.corp/repository/npm/ \
  -t dify-agent-local-sandbox:custom dify-agent-runtime/
```

然后把 `docker/docker-compose.yaml` 中 `local_sandbox` 的 `image` 换成自建镜像
（或用 `.env` 中的镜像变量覆盖）。

Mermaid CLI 的 Puppeteer 浏览器下载不经过 npm registry。构建机无法连接 Google
下载地址时，还需传入 `PUPPETEER_CHROME_DOWNLOAD_BASE_URL` 和
`PUPPETEER_CHROME_HEADLESS_SHELL_DOWNLOAD_BASE_URL` 两个构建参数，指向保留
`<版本>/<平台>/<文件>.zip` 布局的 Chrome for Testing 镜像，例如
`https://cdn.npmmirror.com/binaries/chrome-for-testing`。浏览器缓存在
`/opt/dify-agent-tools/puppeteer`，最终 `dify` 用户通过 `PUPPETEER_CACHE_DIR` 读取。

## 运行时兜底：让 uv / pip 不再尝试外网

在 `docker/envs/core-services/local-sandbox.env` 中设置，见该文件注释。

## 让 Agent 优先使用预装依赖

依赖烘焙进镜像后，还需要告诉 Agent 别再走运行时安装那条路。在
`docker/envs/core-services/dify-agent.env` 中打开：

```
DIFY_AGENT_SANDBOX_OFFLINE_DEPENDENCIES=true
```

开启后，shell 层的系统提示词会切换为离线版本：先探测已装包（`python3 -c "import X"`）、
用 `python3 <script>` 直接执行、不再生成 PEP 723 依赖头和 `uv run --with`，
并把安装失败当作"能力缺失"如实上报，而不是反复换源重试。

默认 `false`，提示词与上游逐字一致，联网部署不受影响。
