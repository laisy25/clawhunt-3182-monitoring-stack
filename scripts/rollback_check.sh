#!/usr/bin/env bash
# 验收 4：删除一个面板后按 README 的「回滚」步骤恢复。
# 演练的是真实回滚路径：文件被误删/改坏 -> git 回到上一提交 -> docker compose up -d 重建 Grafana。
# 用法（在部署过 dev 栈的机器上）：
#   GRAFANA_ADMIN_PASSWORD=... bash scripts/rollback_check.sh
set -euo pipefail
cd "$(dirname "$0")/.."

GRAFANA_URL="${GRAFANA_URL:-http://127.0.0.1:3000}"
DASH_UID="${DASH_UID:-redis-overview}"
DASH_FILE="grafana/dashboards/${DASH_UID}.json"
: "${GRAFANA_ADMIN_PASSWORD:?需要 GRAFANA_ADMIN_PASSWORD（部署脚本可从 .env 取）}"

COMPOSE=(docker compose -f docker-compose.monitoring.yml -f docker-compose.node-agent.yml -f docker-compose.demo.yml)

git config user.email "monitoring-ci@example.invalid"
git config user.name "monitoring-ci"

status_code() {
  curl -s -o /dev/null -w '%{http_code}' -u "admin:${GRAFANA_ADMIN_PASSWORD}" \
    "${GRAFANA_URL}/api/dashboards/uid/${DASH_UID}" || true
}

panel_count() {
  curl -s -u "admin:${GRAFANA_ADMIN_PASSWORD}" "${GRAFANA_URL}/api/dashboards/uid/${DASH_UID}" \
    | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["dashboard"]["panels"]))' 2>/dev/null || echo 0
}

echo "== 回滚演练 1/4：删除前状态 =="
BEFORE_CODE="$(status_code)"
BEFORE_PANELS="$(panel_count)"
echo "   面板 ${DASH_UID}: HTTP ${BEFORE_CODE}，面板数 ${BEFORE_PANELS}"
[ "${BEFORE_CODE}" = "200" ] || { echo "❌ 删除前面板不存在，演练中止"; exit 1; }

echo "== 回滚演练 2/4：模拟误删 ${DASH_FILE} 并重建 Grafana =="
git rm -q "${DASH_FILE}"
git commit -qm "chore: 模拟误删 ${DASH_UID} 面板（回滚演练用，随后 revert）"
"${COMPOSE[@]}" up -d --force-recreate grafana >/dev/null
GONE=0
for _ in $(seq 1 40); do
  if [ "$(status_code)" = "404" ]; then GONE=1; break; fi
  sleep 2
done
echo "   删除后 HTTP $(status_code)（期望 404，等到了 $([ "$GONE" = "1" ] && echo 是 || echo 否)）"
[ "${GONE}" = "1" ] || { echo "❌ 面板没有被删除，演练不成立"; exit 1; }

echo "== 回滚演练 3/4：按 README 回退到上一提交并重建 =="
git revert --no-edit HEAD >/dev/null
git log --oneline -3 | sed 's/^/   /'
"${COMPOSE[@]}" up -d --force-recreate grafana >/dev/null

echo "== 回滚演练 4/4：确认恢复 =="
RESTORED=0
for _ in $(seq 1 45); do
  if [ "$(status_code)" = "200" ]; then RESTORED=1; break; fi
  sleep 2
done
AFTER_PANELS="$(panel_count)"
echo "   恢复后 HTTP $(status_code)（期望 200），面板数 ${AFTER_PANELS}（删除前 ${BEFORE_PANELS}）"
[ "${RESTORED}" = "1" ] || { echo "❌ 回滚后面板没有恢复"; exit 1; }
[ "${AFTER_PANELS}" = "${BEFORE_PANELS}" ] || { echo "❌ 恢复后面板数与删除前不一致"; exit 1; }

echo "✅ 验收 4 通过：删除面板后按 README 回滚步骤可恢复（面板数 ${BEFORE_PANELS} -> 0 -> ${AFTER_PANELS}）"
