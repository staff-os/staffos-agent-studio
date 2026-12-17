#!/usr/bin/env bash
# [staffos] AgentStudio 离线安装 / 升级脚本
#
# 现场反复踩的两类坑，这个脚本各堵一次：
#
# 1) 卷属主。api / worker / agent_backend 以 uid 1001 运行，postgres 以 uid 70 运行，
#    而安装包里 volumes/app/storage 和 volumes/db 是带数据的（初始管理员账号、租户
#    私钥），必须跟着包走。包内属主本身是对的，但只要中间过一次不保属主的传输
#    (tar --no-same-owner、scp -r 展开目录、Windows/SMB 中转)，落地就全成 root:root，
#    api 往存储里写文件直接 Permission denied——现象是上传文件返回 500。
#    compose 里的 init_permissions 容器本可自愈，但它靠 storage/.init_permissions
#    标记文件判断"已经初始化过了"，而这个标记随包一起分发到了新机器，于是它开机就
#    跳过 chown。脚本把标记删掉，再显式对齐属主，两头都堵上。
#
# 2) 访问地址。.env.staffos 里 8 个 URL 变量写的是 <服务器IP> 占位符，漏改任何一个
#    都会在运行期以很隐蔽的方式坏掉（前端拿不到 API、文件预览 404、Webhook 地址错）。
#    脚本集中确认一次 IP 与端口，统一写回 .env，并在启动前拦下没替换干净的占位符。
#
# 用法：
#   sudo ./install.staffos.sh                       # 交互式，自动探测本机 IP
#   sudo ./install.staffos.sh --ip 10.0.39.12 -y    # 非交互
#   sudo ./install.staffos.sh --no-start            # 只做配置与属主修复，不启动
#   sudo ./install.staffos.sh --help
#
# 可重复执行：换 IP、改端口、修权限、升级，跑的都是同一条命令。

set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

ENV_FILE=".env"
ENV_TEMPLATE=".env.staffos"
STORAGE_DIR="./volumes/app/storage"
DB_DIR="./volumes/db/data"

# 容器内运行用户，与镜像保持一致：api/worker/agent_backend 是 dify(1001)，
# postgres 官方 alpine 镜像是 postgres(70)。
STORAGE_UID=1001
STORAGE_GID=1001
DB_UID=70
DB_GID=70

OPT_IP=""
OPT_PORT=""
OPT_SSL_PORT=""
ASSUME_YES=false
START_STACK=true

# ---------------------------------------------------------------- 输出与工具

RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
if [ ! -t 1 ]; then RED=""; GREEN=""; YELLOW=""; BOLD=""; RESET=""; fi

info() { printf '%s\n' "$*"; }
ok()   { printf '%s✔%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '%s!%s %s\n' "$YELLOW" "$RESET" "$*"; }
die()  { printf '%s✘ %s%s\n' "$RED" "$*" "$RESET" >&2; exit 1; }
step() { printf '\n%s== %s ==%s\n' "$BOLD" "$*" "$RESET"; }

usage() {
  sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
  exit 0
}

while [ $# -gt 0 ]; do
  case "$1" in
    --ip)        OPT_IP="${2:-}";       shift 2 ;;
    --port)      OPT_PORT="${2:-}";     shift 2 ;;
    --ssl-port)  OPT_SSL_PORT="${2:-}"; shift 2 ;;
    -y|--yes)    ASSUME_YES=true;       shift ;;
    --no-start)  START_STACK=false;     shift ;;
    -h|--help)   usage ;;
    *)           die "未知参数：$1（--help 看用法）" ;;
  esac
done

# 没有终端就不要停在 read 上等一个永远不会来的回车
[ -t 0 ] || ASSUME_YES=true

confirm() {
  local prompt="$1" reply
  if $ASSUME_YES; then return 0; fi
  read -r -p "$prompt [Y/n] " reply
  case "$reply" in [nN]*) return 1 ;; *) return 0 ;; esac
}

ask() {
  # ask <提示> <默认值>；非交互或直接回车都取默认值
  local prompt="$1" default="$2" reply
  if $ASSUME_YES; then printf '%s' "$default"; return; fi
  read -r -p "$prompt [$default] " reply
  printf '%s' "${reply:-$default}"
}

# .env 读写。值里可能带 / : | & 等字符，统一转义后再交给 sed。
get_env() {
  [ -f "$ENV_FILE" ] || return 0
  sed -nE "s|^[[:space:]]*$1=(.*)$|\1|p" "$ENV_FILE" | tail -n1
}

set_env() {
  local key="$1" value="$2" escaped
  escaped="$(printf '%s' "$value" | sed -e 's/[\&|]/\&/g')"
  if grep -qE "^[[:space:]]*${key}=" "$ENV_FILE"; then
    sed -i -E "s|^[[:space:]]*${key}=.*|${key}=${escaped}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

# ---------------------------------------------------------------- 环境检查

step "环境检查"

[ "$(id -u)" -eq 0 ] || die "需要 root：要给数据卷改属主（chown）。请用 sudo 执行。"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  die "没找到 docker compose，请先安装 Docker Engine + Compose 插件。"
fi
docker info >/dev/null 2>&1 || die "Docker 守护进程没起来，先 systemctl start docker。"
ok "docker compose 可用：$("${COMPOSE[@]}" version --short 2>/dev/null || echo '未知版本')"

[ -f docker-compose.yaml ] || die "当前目录不是安装包的 docker/ 目录：$(pwd)"

if [ ! -f "$ENV_FILE" ]; then
  [ -f "$ENV_TEMPLATE" ] || die "既没有 $ENV_FILE 也没有 $ENV_TEMPLATE，安装包不完整。"
  cp "$ENV_TEMPLATE" "$ENV_FILE"
  ok "已从 $ENV_TEMPLATE 生成 $ENV_FILE"
  FRESH_ENV=true
else
  ok "沿用已有的 $ENV_FILE（升级 / 改配置场景）"
  FRESH_ENV=false
fi

# ---------------------------------------------------------------- 访问地址与端口

step "访问地址与端口"

detect_ip() {
  local ip=""
  # ip route get 只查路由表，不需要目标真的可达，隔离网里同样能问出出口地址
  ip="$(ip -4 route get 1.1.1.1 2>/dev/null |
        awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}')"
  [ -n "$ip" ] || ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  printf '%s' "$ip"
}

# 现有 .env 里若已经填过地址，优先拿它当默认值，避免重跑脚本时又要重新输一遍
current_host=""
current_url="$(get_env CONSOLE_API_URL)"
case "$current_url" in
  http://*|https://*)
    current_host="${current_url#*://}"   # 去掉 scheme
    current_host="${current_host%%/*}"   # 去掉路径
    current_host="${current_host%%:*}"   # 去掉端口
    ;;
esac
case "$current_host" in *'<'*) current_host="" ;; esac   # 还是 <服务器IP> 占位符

default_host="${OPT_IP:-${current_host:-$(detect_ip)}}"
[ -n "$default_host" ] || default_host="127.0.0.1"

HOST="$(ask '对外访问的 IP 或域名（用户浏览器访问的地址，不是容器内地址）' "$default_host")"
[ -n "$HOST" ] || die "访问地址不能为空。"

https_enabled="$(get_env NGINX_HTTPS_ENABLED)"
if [ "$https_enabled" = "true" ]; then
  SCHEME="https"
  default_port="${OPT_SSL_PORT:-${OPT_PORT:-$(get_env EXPOSE_NGINX_SSL_PORT)}}"
  [ -n "$default_port" ] || default_port="443"
  PORT="$(ask 'HTTPS 对外端口' "$default_port")"
  set_env EXPOSE_NGINX_SSL_PORT "$PORT"
  default_port_omitted="443"
else
  SCHEME="http"
  default_port="${OPT_PORT:-$(get_env EXPOSE_NGINX_PORT)}"
  [ -n "$default_port" ] || default_port="80"
  PORT="$(ask 'HTTP 对外端口' "$default_port")"
  set_env EXPOSE_NGINX_PORT "$PORT"
  default_port_omitted="80"
fi

case "$PORT" in
  ''|*[!0-9]*) die "端口不是数字：$PORT" ;;
esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "端口超出范围：$PORT"

# 端口占用检查。本栈自己的 nginx 已经在跑时不算冲突（升级场景）。
port_taken() {
  local port="$1"
  if command -v ss >/dev/null 2>&1; then
    ss -ltnH 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}\$"
  elif command -v netstat >/dev/null 2>&1; then
    netstat -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}\$"
  else
    return 1
  fi
}

if port_taken "$PORT"; then
  if [ -n "$("${COMPOSE[@]}" ps -q nginx 2>/dev/null)" ]; then
    ok "端口 $PORT 由本栈的 nginx 占用（升级场景，正常）"
  else
    warn "端口 $PORT 已被别的进程占用，启动会失败。占用方："
    (ss -ltnp 2>/dev/null || netstat -ltnp 2>/dev/null) | grep -E "[:.]${PORT}[[:space:]]" || true
    confirm "仍然继续？" || die "已中止。换个端口，或先停掉占用方。"
  fi
fi

# 子路径部署（外层 Nginx 用 /dify 这类前缀接入）时，URL 也要带同一前缀
base_path="$(get_env NEXT_PUBLIC_BASE_PATH)"

if [ "$PORT" = "$default_port_omitted" ]; then
  ORIGIN="${SCHEME}://${HOST}"
  WS_ORIGIN="$([ "$SCHEME" = https ] && echo "wss://${HOST}" || echo "ws://${HOST}")"
else
  ORIGIN="${SCHEME}://${HOST}:${PORT}"
  WS_ORIGIN="$([ "$SCHEME" = https ] && echo "wss://${HOST}:${PORT}" || echo "ws://${HOST}:${PORT}")"
fi
BASE_URL="${ORIGIN}${base_path}"

# 下面这些变量全指向同一个对外入口，漏改一个就有一处功能悄悄坏掉，所以一起写
for key in CONSOLE_API_URL CONSOLE_WEB_URL SERVICE_API_URL TRIGGER_URL \
           APP_API_URL APP_WEB_URL FILES_URL; do
  set_env "$key" "$BASE_URL"
done
set_env ENDPOINT_URL_TEMPLATE "${BASE_URL}/e/{hook_id}"
set_env NEXT_PUBLIC_SOCKET_URL "${WS_ORIGIN}${base_path}"
# 插件远程调试的对外地址，默认 localhost 时远程装插件连不上
set_env EXPOSE_PLUGIN_DEBUGGING_HOST "$HOST"

ok "访问地址写入 $ENV_FILE：$BASE_URL"

# ---------------------------------------------------------------- 配置一览

step "配置一览"

printf '  访问地址          %s\n'  "$BASE_URL"
printf '  对外端口          %s (%s)\n' "$PORT" "$SCHEME"
printf '  插件调试端口      %s\n'  "$(get_env EXPOSE_PLUGIN_DEBUGGING_PORT)"
printf '  Next.js 子路径    %s\n'  "${base_path:-（无，标准部署）}"
printf '  内网放行网段      %s\n'  "$(get_env SSRF_PROXY_ALLOW_PRIVATE_IPS)"
printf '  数据库            %s@%s:%s/%s\n' \
       "$(get_env DB_USERNAME)" "$(get_env DB_HOST)" "$(get_env DB_PORT)" "$(get_env DB_DATABASE)"
printf '  企业定制总开关    %s\n'  "$(get_env ENTERPRISE_MODE)"
printf '  StaffOS Platform集成        %s\n'    "$(get_env STAFFOS_PLATFORM_ENABLED)"
# 老部署升级过来的 .env 里没有这一项，取不到值时说清楚是「没写」而不是留一片空白。
data_scoping="$(get_env STAFFOS_DATA_SCOPING_ENABLED)"
printf '  数据分域          %s\n'  "${data_scoping:-false（未配置）}"
webapp_gate="$(get_env STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED)"
printf '  发布页访问控制    %s\n'  "${webapp_gate:-跟随总开关（StaffOS Platform打开时生效）}"
audit_log="$(get_env STAFFOS_AUDIT_LOG_ENABLED)"
audit_days="$(get_env STAFFOS_AUDIT_LOG_RETENTION_DAYS)"
audit_days="${audit_days:-180}"
[ "$audit_days" = "0" ] && audit_kept="永久" || audit_kept="${audit_days} 天"
printf '  操作审计日志      %s，保留 %s\n'  "${audit_log:-跟随总开关}" "$audit_kept"
invocation_log="$(get_env STAFFOS_INVOCATION_LOG_ENABLED)"
printf '  调用日志          %s\n'  "${invocation_log:-跟随总开关}"
# 外送开关打开但没填采集器地址时什么都不送，这里要让人看见是哪一种。
telemetry="$(get_env STAFFOS_TELEMETRY_EXPORT_ENABLED)"
otlp_endpoint="$(get_env ENTERPRISE_OTLP_ENDPOINT)"
printf '  可观测数据外送    %s，采集器 %s\n'  "${telemetry:-跟随总开关}" "${otlp_endpoint:-（未配置，不外送）}"
# 平台加固的三项都是上游变量，升级场景不会改写已有的 .env，所以老部署要在这里看见它们没生效。
# 取不到值按上游默认解读：验签默认开、日志默认永久保留、文件链接默认 300 秒。
signature="$(get_env FORCE_VERIFYING_SIGNATURE)"
retention="$(get_env WORKFLOW_LOG_CLEANUP_ENABLED)"
files_ttl="$(get_env FILES_ACCESS_TIMEOUT)"
printf '  插件签名校验      %s\n'  "${signature:-true（未配置，上游默认）}"
if [ "$retention" = "true" ]; then
  printf '  日志留存          %s 天\n' "$(get_env WORKFLOW_LOG_RETENTION_DAYS)"
else
  printf '  日志留存          %s\n'  "永久（未开启清理）"
fi
printf '  文件链接有效期    %s 秒\n' "${files_ttl:-300}"
hardening_gaps=""
[ "$signature" = "false" ] && hardening_gaps="${hardening_gaps}插件验签已关闭、"
[ "$retention" = "true" ] || hardening_gaps="${hardening_gaps}对话与运行日志永久保留、"
[ -n "$files_ttl" ] && [ "$files_ttl" -gt 86400 ] 2>/dev/null && hardening_gaps="${hardening_gaps}文件链接有效期超过 1 天、"
if [ -n "$hardening_gaps" ]; then
  warn "平台加固未到位：${hardening_gaps%、}。对照 $ENV_TEMPLATE 的同名项调整，见 docs/staffos/platform-hardening.md。"
fi
info ""
info "  以上取自 $ENV_FILE，要改的项直接编辑该文件后重跑本脚本。"

# 占位符体检：<服务器IP> 之外还有一批 <请替换...> 的密钥，漏一个都可能在运行期才炸。
# 只看赋值行——模板里的注释也提到这些占位符，扫进来会误报。
PLACEHOLDER_RE='^[[:space:]]*[A-Za-z_][A-Za-z0-9_]*=.*<[^>]*(服务器IP|请替换)[^>]*>'
if grep -qE "$PLACEHOLDER_RE" "$ENV_FILE"; then
  warn "$ENV_FILE 里还有没替换的占位符："
  grep -nE "$PLACEHOLDER_RE" "$ENV_FILE" | sed 's/^/    /'
  die "先把这些占位符填掉再跑。"
fi

if $FRESH_ENV; then
  warn "首次部署提醒：$ENV_TEMPLATE 里的密钥是包内默认值（DB_PASSWORD / REDIS_PASSWORD /"
  warn "PLUGIN_DAEMON_KEY / DIFY_AGENT_* 等），对外提供服务前应换成随机值。"
  warn "注意 CELERY_BROKER_URL 里内嵌了一份 Redis 密码，改 REDIS_PASSWORD 时要一起改。"
else
  info "  升级场景不动 .env 里的密钥：包内数据库与 volumes/app/storage/privkeys 是配套的。"
fi

confirm "确认以上配置，继续安装？" || die "已中止：地址已写入 $ENV_FILE，但没有改属主、没有启动容器。"

# ---------------------------------------------------------------- 数据卷属主

step "数据卷属主"

# 这是本脚本存在的头号理由，细节见文件开头。
# 顺序要紧：先删标记，再 chown。标记删掉后 init_permissions 容器在后续任何一次
# 启动里都还能再兜一次底；chown 则让这一次启动立刻就是对的，不依赖那个容器。
if [ -f "$STORAGE_DIR/.init_permissions" ]; then
  rm -f "$STORAGE_DIR/.init_permissions"
  ok "删除 $STORAGE_DIR/.init_permissions（随安装包分发的标记，会让 init_permissions 跳过 chown）"
fi

align_owner() {
  local path="$1" uid="$2" gid="$3" label="$4"
  if [ ! -e "$path" ]; then
    info "  $label 不存在，跳过（首次启动时由容器创建）"
    return 0
  fi
  # 先探一下有没有不合规的条目，避免对大目录无谓地 chown -R
  if [ -n "$(find "$path" \( ! -uid "$uid" -o ! -gid "$gid" \) -print -quit 2>/dev/null)" ]; then
    chown -R "$uid:$gid" "$path"
    ok "$label 属主已对齐为 $uid:$gid（$path）"
  else
    ok "$label 属主本来就对（$uid:$gid）"
  fi
}

align_owner "$STORAGE_DIR" "$STORAGE_UID" "$STORAGE_GID" "api/worker/agent_backend 存储"
align_owner "$DB_DIR"      "$DB_UID"      "$DB_GID"      "PostgreSQL 数据目录"

# 其余卷（redis / plugin_daemon / weaviate / sandbox）要么以 root 运行，要么官方镜像
# 的 entrypoint 会自己 chown 数据目录，不需要在这里管。将来若引入以非 root 运行、
# 且卷里带初始数据的服务，往上面加一行 align_owner 即可。

if ! $START_STACK; then
  step "完成（--no-start，没有启动容器）"
  info "启动：${COMPOSE[*]} up -d"
  exit 0
fi

# ---------------------------------------------------------------- 启动与自检

step "启动容器"

"${COMPOSE[@]}" up -d || die "容器启动失败。排查：${COMPOSE[*]} ps 和 ${COMPOSE[*]} logs"

step "启动自检"

# 1. 存储可写——本次现场事故（上传文件 500）的直接检查点。
#    要等 api 容器能接受 exec 才问得出结果，否则测的是"容器还没起来"。
printf '  等待 api 容器就绪'
api_up=false
for _ in $(seq 1 60); do
  if "${COMPOSE[@]}" exec -T api true >/dev/null 2>&1; then
    api_up=true
    break
  fi
  printf '.'
  sleep 2
done
printf '\n'

if $api_up; then
  if "${COMPOSE[@]}" exec -T api sh -c \
       'touch /app/api/storage/.write_check && rm -f /app/api/storage/.write_check' >/dev/null 2>&1; then
    ok "api 容器可写入存储卷"
  else
    warn "api 容器写不了存储卷——上传文件会 500。"
    warn "检查 $STORAGE_DIR 的属主是不是 $STORAGE_UID:$STORAGE_GID，然后重跑本脚本。"
  fi
else
  warn "api 容器两分钟内没起来，跳过存储可写自检。看日志：${COMPOSE[*]} logs api"
fi

# 2. 入口可达。走本机回环，scheme 要跟着 NGINX_HTTPS_ENABLED 走；自签证书用 -k 放过。
if command -v curl >/dev/null 2>&1; then
  if [ "$SCHEME" = "https" ]; then
    probe=(curl -fsSk -o /dev/null --max-time 3 "https://127.0.0.1:${PORT}${base_path}/")
  else
    probe=(curl -fsS -o /dev/null --max-time 3 "http://127.0.0.1:${PORT}${base_path}/")
  fi

  printf '  等待入口就绪'
  health_ok=false
  for _ in $(seq 1 60); do
    if "${probe[@]}" >/dev/null 2>&1; then
      health_ok=true
      break
    fi
    printf '.'
    sleep 2
  done
  printf '\n'

  if $health_ok; then
    ok "入口已就绪 $ORIGIN"
  else
    warn "两分钟内没等到入口响应，用下面的命令看日志："
    info "    ${COMPOSE[*]} ps"
    info "    ${COMPOSE[*]} logs -f api nginx"
  fi
else
  info "  没装 curl，跳过入口可达性检查"
fi

step "完成"
info "控制台：$BASE_URL"
if $FRESH_ENV; then
  info "初始管理员账号见安装说明，初始密码取 $ENV_FILE 里的 INIT_PASSWORD，登录后请立即修改。"
fi
info "查看状态：${COMPOSE[*]} ps"
