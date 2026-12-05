#!/usr/bin/env bash
# 一键部署：渲染凭据 -> 渲染配置 -> 生成抓取目标 -> 起栈 -> 等健康
# 用法：
#   bash scripts/deploy.sh dev                  # dev 全量（含演示库与采集代理）
#   bash scripts/deploy.sh prod --no-demo       # 生产（数据库是客户自有的，不带演示叠层）
#   bash scripts/deploy.sh dev --provider file --secret-file /run/secrets/monitoring.json
set -euo pipefail

ENV_NAME="${1:-dev}"
shift || true

DEMO=1
PROVIDER="${SECRET_PROVIDER:-env}"
SECRET_FILE="${SECRET_FILE:-}"
COMPOSE_FILES=(-f docker-compose.monitoring.yml -f docker-compose.node-agent.yml)

while [ $# -gt 0 ]; do
  case "$1" in
    --no-demo) DEMO=0 ;;
    --provider) PROVIDER="$2"; shift ;;
    --secret-file) SECRET_FILE="$2"; shift ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
  shift
done

cd "$(dirname "$0")/.."

if [ "$DEMO" = "1" ]; then
  COMPOSE_FILES+=(-f docker-compose.demo.yml)
fi

echo "== 1/5 从凭据服务取口令 =="
RENDER_ARGS=(--provider "$PROVIDER" --env-name "$ENV_NAME" --out .env)
if [ -n "$SECRET_FILE" ]; then RENDER_ARGS+=(--secret-file "$SECRET_FILE"); fi
if [ "$DEMO" = "1" ]; then RENDER_ARGS+=(--demo); fi
python3 scripts/render_env.py "${RENDER_ARGS[@]}"

echo "== 1.5/5 校验监听地址 =="
BIND_ADDR="$(grep -E '^MONITORING_BIND_ADDR=' .env | head -1 | cut -d= -f2-)"
if [ "$ENV_NAME" = "prod" ] && { [ -z "$BIND_ADDR" ] || [ "$BIND_ADDR" = "127.0.0.1" ]; }; then
  echo "❌ 生产环境必须把 MONITORING_BIND_ADDR 设成运维节点私网 IP（当前：${BIND_ADDR:-未设置}）" >&2
  echo "   默认 127.0.0.1 只给 dev；生产要经堡垒机/内网 LB 访问，这里强制拦一道。" >&2
  exit 2
fi
echo "   监听地址 ${BIND_ADDR:-默认}（env=$ENV_NAME）"

echo "== 2/5 按节点清单生成抓取目标 =="
python3 scripts/gen_targets.py \
  --inventory "inventory/nodes.${ENV_NAME}.yml" \
  --out prometheus/targets

echo "== 3/5 渲染 Prometheus / Alertmanager 配置 =="
python3 scripts/render_config.py --env-file .env

echo "== 4/5 起栈 =="
docker compose "${COMPOSE_FILES[@]}" up -d

if [ "$DEMO" = "1" ]; then
  echo "== 4.5/5 给演示库建只读监控账号（口令来自 .env，不回显）=="
  set -a; . ./.env; set +a
  for i in $(seq 1 30); do
    if docker compose "${COMPOSE_FILES[@]}" exec -T postgres pg_isready -U app -d appdb >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
  # postgres 初始化脚本还没跑完时 pg_stat_statements 可能不存在，重试三次
  for attempt in 1 2 3; do
    if docker compose "${COMPOSE_FILES[@]}" exec -T postgres \
      psql -U app -d appdb -v ON_ERROR_STOP=1 -v monitor_password="$PG_MONITOR_PASSWORD" \
      -f - < exporters/postgres/01-monitor-role.sql >/dev/null 2>&1; then
      break
    fi
    echo "   建只读账号第 ${attempt} 次未成功，2s 后重试"
    sleep 2
  done
  docker compose "${COMPOSE_FILES[@]}" exec -T postgres \
    psql -U app -d appdb -v ON_ERROR_STOP=1 -v monitor_password="$PG_MONITOR_PASSWORD" \
    -f - < exporters/postgres/01-monitor-role.sql >/dev/null
  echo "   只读账号 monitor 已就绪（pg_monitor + pg_stat_statements 只读）"
fi

echo "== 5/5 等 Prometheus / Grafana 就绪 =="
for i in $(seq 1 60); do
  prom_ok=0; graf_ok=0
  curl -fsS http://127.0.0.1:9090/-/ready >/dev/null 2>&1 && prom_ok=1
  curl -fsS http://127.0.0.1:3000/api/health >/dev/null 2>&1 && graf_ok=1
  if [ "$prom_ok" = "1" ] && [ "$graf_ok" = "1" ]; then
    break
  fi
  sleep 2
done

if [ "$prom_ok" != "1" ] || [ "$graf_ok" != "1" ]; then
  echo "❌ 服务未在 120s 内就绪（prometheus=$prom_ok grafana=$graf_ok）" >&2
  docker compose "${COMPOSE_FILES[@]}" ps >&2 || true
  exit 1
fi

echo "✅ 部署完成"
echo "   Prometheus  http://127.0.0.1:9090   （只绑私网/回环）"
echo "   Grafana     http://127.0.0.1:3000   （未登录跳登录页，无注册入口）"
echo "   Alertmanager http://127.0.0.1:9093"
