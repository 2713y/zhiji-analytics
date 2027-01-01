#!/usr/bin/env bash
# 国内低配云服务器（2G/4G 内存，无域名、无 HTTPS）三分钟上线脚本。
#
#   curl -fsSL https://raw.githubusercontent.com/2713y/zhiji-analytics/main/deploy-cn.sh | bash
#   # 或者仓库已在服务器上：
#   ./deploy-cn.sh
#
# 做的事：装 Docker（国内镜像源）→ 生成 .env 随机密钥 → docker compose 构建并启动 → 健康检查 → 打印访问地址。
# 幂等：重复执行只会重建容器，不会重置数据库（数据在 named volume 里）。
set -euo pipefail

REPO_URL="${ZHIJI_REPO_URL:-https://github.com/2713y/zhiji-analytics.git}"
APP_DIR="${ZHIJI_APP_DIR:-$HOME/zhiji-analytics}"
PUBLIC_PORT="${ZHIJI_PUBLIC_PORT:-8000}"

log() { printf '\033[1;32m[deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[deploy]\033[0m %s\n' "$*" >&2; }
die() { warn "$*"; exit 1; }

need_root() {
  if [ "$(id -u)" -ne 0 ] && ! command -v sudo >/dev/null; then
    die "需要 root 或 sudo 才能安装 Docker"
  fi
}
may_sudo() { if [ "$(id -u)" -eq 0 ]; then "$@"; else sudo "$@"; fi; }

random_secret() {
  if command -v openssl >/dev/null; then
    openssl rand -hex "$1"
  else
    head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

# ---------- 1. 依赖 ----------
need_root
if ! command -v docker >/dev/null; then
  log "未检测到 Docker，使用国内镜像源安装……"
  if command -v apt-get >/dev/null; then
    may_sudo apt-get update -qq
    may_sudo apt-get install -y -qq ca-certificates curl git
    curl -fsSL https://get.docker.com | may_sudo bash -s -- --mirror Aliyun
  elif command -v yum >/dev/null; then
    may_sudo yum install -y -q ca-certificates curl git
    curl -fsSL https://get.docker.com | may_sudo bash -s -- --mirror Aliyun
  else
    die "只支持 apt/yum 系发行版；请手动安装 Docker 后重跑"
  fi
fi
command -v git >/dev/null || die "缺少 git"
DOCKER="docker"; may_sudo docker info >/dev/null 2>&1 || DOCKER="sudo docker"
$DOCKER compose version >/dev/null 2>&1 || die "需要 docker compose v2（Docker 20.10+ 自带）"

# ---------- 2. 代码 ----------
if [ -f "$(dirname "$0")/docker-compose.yml" ]; then
  APP_DIR="$(cd "$(dirname "$0")" && pwd)"
  log "使用当前目录：$APP_DIR"
else
  if [ -d "$APP_DIR/.git" ]; then
    log "更新已有仓库：$APP_DIR"
    git -C "$APP_DIR" pull --ff-only
  else
    log "克隆仓库到 $APP_DIR"
    git clone --depth 1 "$REPO_URL" "$APP_DIR"
  fi
fi
cd "$APP_DIR"

# ---------- 3. 环境变量（只生成一次，之后保留用户修改） ----------
if [ ! -f .env ]; then
  log "生成 .env（随机密钥）"
  cat > .env <<EOF
# 由 deploy-cn.sh 生成于 $(date -u +%Y-%m-%dT%H:%M:%SZ)，改完记得重启：docker compose up -d
ZHIJI_PUBLIC_PORT=$PUBLIC_PORT
ZHIJI_DATABASE_URL=sqlite+pysqlite:////data/zhiji.db
ZHIJI_QR_SECRET=$(random_secret 24)
ZHIJI_JWT_SECRET=$(random_secret 32)
ZHIJI_ADMIN_RESET_TOKEN=$(random_secret 16)
ZHIJI_AUTH_ENFORCE_WRITES=true
ZHIJI_SANDBOX_AUTO_RESET_HOURS=6
ZHIJI_LLM_DAILY_QUOTA=300
ZHIJI_REDIS_URL=redis://redis:6379/0
# 4G 内存可改成 2
ZHIJI_WORKERS=1
EOF
  chmod 600 .env
else
  log "沿用已有 .env"
fi

# ---------- 4. 构建并启动 ----------
log "构建镜像并启动（首次约 3-6 分钟，取决于网络）"
$DOCKER compose up -d --build

# ---------- 5. 健康检查 ----------
log "等待健康检查通过……"
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${PUBLIC_PORT}/api/v1/health" >/dev/null 2>&1; then
    ok=1; break
  fi
  sleep 3
done
if [ "${ok:-0}" != "1" ]; then
  warn "健康检查超时，最近日志："
  $DOCKER compose logs --tail 50 app || true
  die "启动失败，请按上面的日志排查"
fi

IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || echo '<服务器公网IP>')"
cat <<EOF

============================================================
 织机已上线： http://${IP}:${PUBLIC_PORT}
 扫码页：     http://${IP}:${PUBLIC_PORT}/scan
 演示身份：   页面右上角「访客只读 / 店员扫码 / 店长全权」
 管理令牌：   grep ZHIJI_ADMIN_RESET_TOKEN .env
 查看日志：   $DOCKER compose logs -f app
 停止服务：   $DOCKER compose down
============================================================
提示：云厂商安全组需要放行 ${PUBLIC_PORT} 端口；无域名时手机摄像头可能被浏览器禁用，
      扫码页提供「上传二维码图片」兜底。
EOF
