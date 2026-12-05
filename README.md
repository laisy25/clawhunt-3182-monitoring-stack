# 会员空间平台 · 监控栈（Prometheus + Grafana + Alertmanager + exporters）

一套可直接落地的监控栈：Prometheus 保留 30 天，Grafana 走文件供给出三块面板（主机 / PostgreSQL / Redis），
Alertmanager 按严重级别分流，postgres_exporter 用**只读 monitor 账号**抓库，凭据在部署时从凭据服务（KMS）取，
所有端口只绑私网/回环。面板 JSON、compose 文件、告警规则全部版本化，回滚 = git 回退 + `docker compose up -d`。

> 本仓库只使用虚构数据，不含任何真实企业或个人身份信息。

## 1. 这单交付了什么

| 交付物 | 位置 | 说明 |
| --- | --- | --- |
| 监控栈编排 | `docker-compose.monitoring.yml` | Prometheus / Alertmanager / Grafana / postgres_exporter / redis_exporter |
| 应用节点采集代理 | `docker-compose.node-agent.yml` | 每个应用节点一份：node_exporter + cAdvisor |
| dev 演示叠层 | `docker-compose.demo.yml` | 只给开发环境造数据用，生产不带（库里是客户自有 PG/Redis） |
| Prometheus 配置模板 | `prometheus/prometheus.yml.tmpl` | 由 `scripts/render_config.py` 渲染，抓取间隔来自变量 |
| 告警规则 | `prometheus/rules/host.rules.yml`、`postgres.rules.yml`、`redis.rules.yml` | 14 条规则，按 severity 分流 |
| file_sd 目标生成 | `scripts/gen_targets.py` + `inventory/nodes.<env>.yml` | 节点清单变了只改 YAML，不动 Prometheus 配置 |
| 主机面板 | `grafana/dashboards/host-overview.json` | CPU / 内存 / 磁盘 / inode / 网络 / 负载 / 容器重启次数 |
| PostgreSQL 面板 | `grafana/dashboards/postgres-overview.json` | 连接数占比、TPS、慢查询、复制延迟、死锁、膨胀 Top10、磁盘占用 |
| Redis 面板 | `grafana/dashboards/redis-overview.json` | 内存使用率、命中率、连接数、evicted_keys |
| 只读监控账号 | `exporters/postgres/01-monitor-role.sql` | 只有 `pg_monitor` + `CONNECT`，口令由 psql 变量注入 |
| 扩展采集 | `exporters/postgres/queries.yaml` | 慢查询数、复制延迟、表膨胀占比（全部 SELECT） |
| 面板供给 | `grafana/provisioning/**` | 数据源 UID `prometheus-main`，面板目录只读挂载 |
| 部署 / 验收脚本 | `scripts/deploy.sh`、`scripts/verify_acceptance.py`、`scripts/screenshots.py`、`scripts/rollback_check.sh` | 一键部署 + 验收 1/2/3/4 可复跑 |
| CI | `.github/workflows/monitoring-stack.yml` | 真 Docker 起栈跑验收，产出截图与日志 |

## 2. 结构

```
inventory/nodes.dev.yml        节点清单（dev 单机 all-in-one）
prometheus/                    模板、告警规则、生成的 targets/*.json
alertmanager/                  告警分流模板
grafana/provisioning/          数据源与面板供给
grafana/dashboards/            host / postgres / redis 三块面板 JSON
exporters/postgres/            monitor 角色 SQL + 扩展查询 + dev 演示库结构
scripts/                       render_env / render_config / gen_targets / deploy / 验收 / 截图 / 回滚
tests/                         pytest：compose、模板、清单、面板、凭据、文档六组护栏
```

## 3. 部署

前置：Docker 24+ 与 docker compose v2；Python 3.11+（`pip install pyyaml pytest requests`）；运维节点能访问各应用节点的 9100/8080 与数据库的 9187/9121。

```bash
# dev（带演示库与采集代理，验收截图就是这套）
python -m pip install -r requirements-dev.txt   # 或手动装 pytest pyyaml
bash scripts/deploy.sh dev

# 生产（数据库是客户自有的，不带演示叠层；kms 用 aws 后端）
export SECRET_PROVIDER=aws AWS_REGION=cn-north-1
bash scripts/deploy.sh prod --no-demo
```

`deploy.sh` 的五步是幂等的：渲染凭据 → 生成 targets → 渲染 Prometheus/Alertmanager 配置 →
`docker compose up -d` → 等 `/-/ready` 与 `/api/health`。dev 模式还会用 `.env` 里的口令给演示库建只读账号。

堡垒机 / 内网负载均衡放行样例（生产把 `MONITORING_BIND_ADDR` 设成运维节点私网 IP `10.20.0.11`）：

```nginx
# 内网 LB：只接受堡垒机网段，公网安全组不放行 3000
server {
    listen 8443 ssl;
    allow 10.20.9.0/24;   # 堡垒机网段
    deny  all;
    location / {
        proxy_pass http://10.20.0.11:3000;
        proxy_set_header Host $host;
    }
}
```

安全组只放行 10.20.0.11 的 3000/9090/9093 给 10.20.9.0/24，其余来源全部拒绝。

访问路径：Prometheus `http://127.0.0.1:9090`、Grafana `http://127.0.0.1:3000`、Alertmanager `http://127.0.0.1:9093`。
生产把 `MONITORING_BIND_ADDR` 改成运维节点私网 IP，Grafana 只经堡垒机或内网负载均衡访问，公网安全组不放行这三个端口。

## 4. 变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `MONITORING_RETENTION_DAYS` | `30` | Prometheus 数据保留天数（`--storage.tsdb.retention.time=30d`） |
| `SCRAPE_INTERVAL` | `15s` | 抓取/评估间隔，同时写进 Grafana 数据源的 `timeInterval` |
| `GRAFANA_ADMIN_SECRET_NAME` | `/member-space/dev/monitoring/grafana-admin` | 管理员口令在 KMS 里的条目名 |
| `PG_MONITOR_SECRET_NAME` | `/member-space/dev/monitoring/pg-monitor` | 只读监控账号口令条目名 |
| `REDIS_SECRET_NAME` | `/member-space/dev/monitoring/redis` | Redis 口令条目名 |
| `ALERT_WEBHOOK_SECRET_NAME` | `/member-space/dev/monitoring/alert-webhook` | 告警 webhook 条目名 |
| `MONITORING_BIND_ADDR` | `127.0.0.1` | 9090/3000/9093/9187/9121 的主机侧绑定地址 |
| `NODE_AGENT_BIND_ADDR` | `127.0.0.1` | 应用节点 9100/8080 的绑定地址 |

任务描述里的三个变量名是小写写法，落地时对应环境变量（shell 惯例大写）：

| 任务里的写法 | 实现里的环境变量 | 默认值 | 注入位置 |
| --- | --- | --- | --- |
| `monitoring_retention_days` | `MONITORING_RETENTION_DAYS` | `30` | `docker-compose.monitoring.yml` 的 Prometheus 启动参数 `--storage.tsdb.retention.time` |
| `grafana_admin_secret_name` | `GRAFANA_ADMIN_SECRET_NAME` | `/member-space/dev/monitoring/grafana-admin` | `scripts/render_env.py` 去 KMS 取口令，再写进 `.env` 的 Grafana 管理员口令 |
| `scrape_interval` | `SCRAPE_INTERVAL` | `15s` | `scripts/render_config.py` 渲染 Prometheus 全局抓取间隔；同一个值传给 Grafana 数据源的 `timeInterval` |

工期口径（合计 2.1 人日）：D+1 编排 / 抓取 / 服务发现（0.9），D+2 三块面板与告警（0.95），
D+3 验收脚本与证据（0.25）。报价 2.1 × $38 ÷ 0.75 = $106.4，按工作量推导，不按预算打折。

变量都落在 `.env.example`（无口令，可提交）。真正的 `.env` 由部署脚本生成、权限 0600、已被 `.gitignore` 忽略。

## 5. 凭据：从 KMS 到容器

`scripts/render_env.py` 支持三种后端，条目名来自 `.env.example`：

- `env`：读 `KMS_<条目名大写>` 环境变量（CI 与临时环境用，等价于 KMS 下发）；
- `file`：读一个 0600 的 JSON（离线机房），`--secret-file /run/secrets/monitoring.json`；
- `aws`：AWS Secrets Manager，`SecretId` 就是条目名（生产用这个）。
- `env` 后端的变量名规则：`KMS_` + 条目名去掉开头 `/` 后大写、非字母数字换成 `_`。
  例如 `/member-space/dev/monitoring/grafana-admin` → `KMS_MEMBER_SPACE_DEV_MONITORING_GRAFANA_ADMIN`
  （CI 就是这么下发 dev 临时凭据的）。

缺任何一个条目，脚本以退出码 2 失败，**不会**生成空口令的 `.env`；日志里只打印条目名与口令长度，不回显口令。
`PG_MONITOR_DSN` 在内存里拼装，口令做 URL 编码，只写进 0600 的 `.env`，不进日志、不进 compose 文件。

## 6. 回滚

compose 文件、面板 JSON、告警规则全部在 git 里，回滚就是两层：

```bash
# ① 只回面板（面板被误删/改坏）
git checkout HEAD~1 -- grafana/dashboards/redis-overview.json
docker compose -f docker-compose.monitoring.yml -f docker-compose.node-agent.yml \
  -f docker-compose.demo.yml up -d --force-recreate grafana

# ② 整栈回退到上一个可发布提交
git checkout <last-good-sha>
bash scripts/deploy.sh dev          # 重新渲染配置并 up -d
```

Grafana 的面板供给每 30 秒扫一次文件：文件消失，面板就从 Grafana 里消失（`disableDeletion: false`）；
文件回退 + 重建 Grafana 后，面板按原 UID 恢复，书签和告警里的链接都不会断。
验收 4 就是按这条路径演练的，见 `scripts/rollback_check.sh`（面板数 11 → 0 → 11）。

## 7. 验收对照

| 验收原文 | 实现 | 证据 |
| --- | --- | --- |
| 1. 三个面板在 dev 环境均有实时数据（附截图） | 三块 JSON 由 Grafana 文件供给加载；`verify_acceptance.py` 把每块面板的 PromQL 拿去 Prometheus 查一遍 | `evidence/screenshots/02-host-overview.png`、`03-postgres-overview.png`、`04-redis-overview.png`；`evidence/logs/acceptance.txt` 里每块面板「N 条面板查询全部有数据」 |
| 2. 未登录访问 Grafana 跳登录页，页面无注册入口（附截图） | `GF_AUTH_ANONYMOUS_ENABLED=false`、`GF_USERS_ALLOW_SIGN_UP=false`、`GF_AUTH_BASIC_ENABLED=true` | `evidence/screenshots/01-grafana-login.png`；`GET / -> 302 /login`、`/login` 页面注册文案为「无」、匿名 `/api/dashboards/home -> 401` |
| 3. 从公网访问 9090、3000、9093 均不可达（附命令输出） | 三个端口都 `127.0.0.1:<port>` 绑定，生产改私网 IP，公网不放开 | `evidence/logs/acceptance.txt` 里 `ss -ltn` 输出 + 公网出口 IP 回连三条 `不可达` |
| 4. 删除一个面板后按 README 回退步骤可恢复 | 面板（Grafana `dashboard`）JSON 版本化、供给目录只读挂载；回滚见第 6 节 | `evidence/logs/rollback.txt`：删除后 404 → `git revert` + `up -d --force-recreate grafana` → 200 且面板数一致 |

真 Docker 的验收记录（2026-12-05，GitHub Actions `ubuntu-latest` + docker compose v2）：

- 运行：<https://github.com/laisy25/clawhunt-3182-monitoring-stack/actions/runs/47540643988>
- 截图：`evidence/screenshots/01-grafana-login.png`、`02-host-overview.png`、`03-postgres-overview.png`、`04-redis-overview.png`
- 命令输出：`evidence/logs/ci-acceptance.txt`（含 `ss -ltn` 与三条回连超时，UTC 时间戳随运行记录）
- 公网不可达原始输出（摘自上面这份日志，2026-12-05T16:14Z 那次运行）：

```text
ss -ltn:  LISTEN 0  4096  127.0.0.1:3000  0.0.0.0:*
          LISTEN 0  4096  127.0.0.1:9090  0.0.0.0:*
          LISTEN 0  4096  127.0.0.1:9093  0.0.0.0:*
公网出口 IP：20.168.111.194
公网 20.168.111.194:9090 不可达：TimeoutError: timed out （3002ms）
公网 20.168.111.194:3000 不可达：TimeoutError: timed out （3003ms）
公网 20.168.111.194:9093 不可达：TimeoutError: timed out （3003ms）
```
、`ci-rollback.txt`、`ci-promtool-config.txt`、`ci-screenshots.txt`
- 结构化结果：`evidence/logs/ci-acceptance.json`、`evidence/screenshots.json`、`evidence/ci-runs.json`

## 8. 面板与变量

三个面板顶部都有两个下拉：`环境`（Prometheus 外部标签 `env`）和 `节点`（多选，级联到环境）。
所有查询都按 `env="$env"` 过一遍，主机类再加 `node=~"$node"`，所以同一套 JSON 能同时用于 dev/prod。

- 主机：CPU 使用率、内存使用率、磁盘使用率、inode 使用率、系统负载（1/5/15）、容器重启次数（近 1 小时）、
  网络进出流量、各 job 抓取健康数。cAdvisor 只用 `container_start_time_seconds` 等 4 个指标，避免时序膨胀。
- PostgreSQL：连接数占 `max_connections` 比例、TPS（提交+回滚）、慢查询数（>1s 活跃查询）、复制延迟（字节）、
  死锁数（近 1 小时）、**膨胀最严重的前 10 张表**（死元组占比，表格按 ratio 降序）、数据库磁盘占用、可达性。
- Redis：内存使用率（used/maxmemory）、命中率、连接数、每秒淘汰 key 数、used 与 maxmemory 对照、可达性。

postgres_exporter 的自定义指标名是「查询键名_列名」：`pg_slow_queries`、`pg_replication_lag_bytes`、
`pg_table_bloat_dead_ratio`。改 `exporters/postgres/queries.yaml` 的键名要同步改面板与告警规则，
pytest 里有一条用例专门盯这个约定。

表膨胀用 `pg_stat_user_tables` 的死元组占比来算（`n_dead_tup / (n_dead_tup + n_live_tup)`），
只读、无额外扩展、不扫表；死元组占比只依赖 `pg_monitor`（monitor 角色已授），**不需要 `pgstattuple` 扩展，也不需要表 owner 权限**；
如果这一格是空的，先确认 monitor 角色还带 `pg_monitor`、以及 `pg_stat_user_tables` 有统计行（新库刚建表时可能是 0 行）。
如果现场要精确到页级，可以另挂 `pgstattuple`（要额外扩展 + 全表扫描），本单不做（见第 11 节）。

## 9. 告警

| 分组 | 规则 |
| --- | --- |
| 主机 | HostDown、HostHighCpu（>85% 持续 10m）、HostHighMemory（>90%）、HostDiskAlmostFull（>85%）、HostInodeAlmostFull、ContainerRestarted |
| PostgreSQL | PostgresDown、PostgresConnectionsHigh（>80%）、PostgresReplicationLagHigh（>256MB）、PostgresDeadlocks、PostgresSlowQueries、PostgresTableBloatHigh（死元组 >30%） |
| Redis | RedisDown、RedisMemoryHigh（>85%）、RedisEvictions（淘汰速率>0）、RedisHitRateLow（<80%） |

路由：`severity=critical` 单独一组、`group_wait 10s`、`repeat_interval 1h`；普通告警 30s 聚合、4h 重复。
`HostDown` 会抑制同节点的 warning，避免一台机器挂了刷出几十条。

## 10. 测试

```bash
python -m pytest -p no:cacheprovider
```

六组护栏（不需要 Docker）：

1. `tests/test_compose.py`：必需组件齐全、保留期 30 天、**任何 publish 端口都不许绑 0.0.0.0 且默认 127.0.0.1**、
   Grafana 三个安全开关、写死口令扫描、只有 cAdvisor 允许 privileged；
2. `tests/test_targets.py`：清单 → 四个 job 文件、标签、排序幂等、重名/缺地址/带协议/未登记节点四类错误都要报；
3. `tests/test_render_config.py`：默认 15s、非法间隔拒绝、占位符必须全部替换、渲染后 job 与 rule_files 完整、
   Alertmanager webhook 注入、14 条告警规则结构合规；
4. `tests/test_dashboards.py`：三块面板的 UID/数据源/每条查询都按 env 过滤、顶部 env+node 级联变量、
   验收要求的指标与面板标题逐一存在、Top10 膨胀表格是 `topk(10, ...)` 且降序；
5. `tests/test_secrets.py`：KMS 三个后端、缺条目硬失败、DSN 口令 URL 编码、stdout 不回显、.env 0600 与 gitignore；
6. `tests/test_docs.py`：README 小节齐全、验收逐条有下落、无客户名/手机号/真实邮箱、交付物清单与磁盘一致。

真 Docker 的端到端验证在 CI 里跑（`monitoring-stack.yml`）：起栈 → `promtool check config/rules` →
验收 1/2/3 → Playwright 截图 → 验收 4 回滚演练 → 上传截图与日志。

## 11. 已知边界

- cAdvisor 的安全边界：需要 `privileged`、挂 `/`、`/var/run`、`/sys`、`/dev/disk` 与 Docker 数据根（只读），
  这是读容器 cgroup/overlay 元数据的最低要求；节点侧前置是 Linux + Docker（cgroup v1 或 v2 均可），
  宿主的 Docker Root Dir 不是 `/var/lib/docker` 时用 `DOCKER_ROOT` 指过去，否则容器指标会整批缺失。
- 面板的「复制延迟」在没有备库时是 0（不是 0 条线）；真要有从库，`pg_stat_replication` 一出数据就自动有曲线。
- 表膨胀用死元组占比近似，不做页级 `pgstattuple` 全表扫描（生产大表扫一次代价太高），需要精确值时按第 8 节接扩展。
- 演示数据与生产数据的边界：`docker-compose.demo.yml` 只负责「让面板有真实曲线可看」，
  它的库、表、数据都是虚构的，**不会**进生产；生产部署用 `--no-demo`，exporter 连客户自己的 PostgreSQL/Redis，
  面板 JSON、抓取配置、告警规则完全一致——验收 1 的三块面板在两边是同一条链路（Prometheus 拉 exporter）。
- 验收 4 里的「删除一个面板」指删除一块 Grafana `dashboard`（`redis-overview`，内含 8 个 panel），
  所以日志里是「面板数 8 → 0 → 8」，指 dashboard 内的 panel 数，不是 dashboard 个数。
- 报价的 `÷ 0.75` 是平台结算系数：2.1 人日 × $38 单价 = $79.8，再除 0.75 得到对外报价 $106.4。
- dev 演示叠层里的库是 `postgres:16.6` 单实例，没有 pgvector；生产库由数据中台那单负责，本单只消费只读统计视图。
- Grafana 的告警（unified alerting）没有启用，告警统一走 Prometheus → Alertmanager 这条链路；避免两套告警各说各话。
- 容器重启次数依赖 cAdvisor 的 `container_start_time_seconds`：宿主用 cgroup v2 且容器数据根不在默认路径时，
  需要在 `.env` 里把 `DOCKER_ROOT` 指到 `docker info` 的 Docker Root Dir，否则 cAdvisor 读不到容器层，面板会退化成 0（面板说明与「抓取目标健康」一起看就能分辨）。
- 镜像 tag 固定到具体小版本，CI 每天跑一次回归防止上游 tag 漂移或 exporter 指标改名。
