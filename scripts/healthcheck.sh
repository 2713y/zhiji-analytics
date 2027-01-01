#!/usr/bin/env bash
# 存活探测：给 cron / 云监控拨测用。任一检查失败即非 0 退出。
#
#   BASE_URL=https://zhiji.example.com ./scripts/healthcheck.sh
set -euo pipefail

# ZHIJI_PUBLIC_PORT 允许写成 "127.0.0.1:8000"（只监听本机），这里只取端口部分
PORT="${ZHIJI_PUBLIC_PORT:-8000}"
PORT="${PORT##*:}"
BASE_URL="${BASE_URL:-http://127.0.0.1:$PORT}"
TIMEOUT="${HEALTHCHECK_TIMEOUT:-5}"

fail() {
    echo "FAIL $1" >&2
    exit 1
}

body="$(curl -fsS --max-time "$TIMEOUT" "$BASE_URL/api/v1/health")" || fail "health 不可达：$BASE_URL"
echo "health: $body"
grep -q '"status":"ok"' <<<"$body" || fail "health 状态异常"
grep -q '"database":"ok"' <<<"$body" || fail "数据库异常"

code="$(curl -s -o /dev/null -w '%{http_code}' --max-time "$TIMEOUT" "$BASE_URL/")" || fail "首页不可达"
[[ "$code" == "200" ]] || fail "首页返回 $code"

docs_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time "$TIMEOUT" "$BASE_URL/docs")" || true
[[ "$docs_code" == "404" ]] || echo "WARN /docs 返回 $docs_code（公网部署应为 404，可设 ZHIJI_ENABLE_DOCS=false）" >&2

echo "OK $BASE_URL"
