#!/usr/bin/env python3
"""生成 Grafana 11 面板 JSON（一次性工具，产物提交到 grafana/dashboards/）。"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "grafana" / "dashboards"
DS = {"type": "prometheus", "uid": "prometheus-main"}
DS_REF = {"type": "prometheus", "uid": "prometheus-main"}


def var(name, label, query, multi=False, include_all=False, current_all=False, hide=0):
    return {
        "current": (
            {"selected": True, "text": "All", "value": "$__all"}
            if current_all
            else {"selected": False, "text": "", "value": ""}
        ),
        "datasource": DS_REF,
        "definition": query,
        "hide": hide,
        "includeAll": include_all,
        "label": label,
        "multi": multi,
        "name": name,
        "options": [],
        "query": {"query": query, "refId": "StandardVariableQuery"},
        "refresh": 1,
        "regex": "",
        "skipUrlSync": False,
        "sort": 1,
        "type": "query",
    }


def target(expr, legend="", ref="A", instant=False, table=False):
    t = {
        "datasource": DS_REF,
        "editorMode": "code",
        "expr": expr,
        "legendFormat": legend,
        "range": not instant,
        "refId": ref,
    }
    if instant:
        t["instant"] = True
    if table:
        t["format"] = "table"
    return t


def ts(panel_id, title, targets, grid, unit="percent", desc="", fill=10, stack=False):
    return {
        "datasource": DS,
        "description": desc,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "palette-classic"},
                "custom": {
                    "axisCenteredZero": False,
                    "axisColorMode": "text",
                    "axisLabel": "",
                    "axisPlacement": "auto",
                    "barAlignment": 0,
                    "drawStyle": "line",
                    "fillOpacity": fill,
                    "gradientMode": "none",
                    "hideFrom": {"legend": False, "tooltip": False, "viz": False},
                    "insertNulls": False,
                    "lineInterpolation": "smooth",
                    "lineWidth": 2,
                    "pointSize": 5,
                    "scaleDistribution": {"type": "linear"},
                    "showPoints": "never",
                    "spanNulls": 3600000,
                    "stacking": {"group": "A", "mode": "normal" if stack else "none"},
                    "thresholdsStyle": {"mode": "dashed"},
                },
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [
                        {"color": "green", "value": None},
                        {"color": "orange", "value": 70},
                        {"color": "red", "value": 85},
                    ],
                },
                "unit": unit,
            },
            "overrides": [],
        },
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "legend": {"calcs": ["lastNotNull", "max"], "displayMode": "table", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
        "targets": targets,
        "title": title,
        "type": "timeseries",
    }


def stat(panel_id, title, expr, grid, unit="short", desc="", legend="", thresholds=None, graph="area"):
    return {
        "datasource": DS,
        "description": desc,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": thresholds
                    or [{"color": "green", "value": None}, {"color": "red", "value": 1}],
                },
                "unit": unit,
            },
            "overrides": [],
        },
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "colorMode": "value",
            "graphMode": graph,
            "justifyMode": "auto",
            "orientation": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "showPercentChange": False,
            "textMode": "auto",
            "wideLayout": True,
        },
        "targets": [target(expr, legend, instant=True)],
        "title": title,
        "type": "stat",
    }


def table(panel_id, title, expr, grid, desc="", sort_field="ratio", overrides=None):
    return {
        "datasource": DS,
        "description": desc,
        "fieldConfig": {
            "defaults": {
                "color": {"mode": "thresholds"},
                "custom": {
                    "align": "auto",
                    "cellOptions": {"type": "auto"},
                    "filterable": False,
                    "inspect": False,
                },
                "mappings": [],
                "thresholds": {
                    "mode": "absolute",
                    "steps": [{"color": "text", "value": None}],
                },
            },
            "overrides": overrides or [],
        },
        "gridPos": grid,
        "id": panel_id,
        "options": {
            "cellHeight": "sm",
            "footer": {"countRows": False, "fields": "", "reducer": ["sum"], "show": False},
            "showHeader": True,
            "sortBy": [{"desc": True, "displayName": sort_field}],
        },
        "targets": [target(expr, "", instant=True, table=True)],
        "title": title,
        "type": "table",
        "transformations": [
            {"id": "organize", "options": {"excludeByName": {"Time": True, "Value": True, "__name__": True}}}
        ],
    }


def dash(uid, title, panels, variables, desc):
    return {
        "annotations": {
            "list": [
                {
                    "builtIn": 1,
                    "datasource": {"type": "grafana", "uid": "-- Grafana --"},
                    "enable": True,
                    "hide": True,
                    "iconColor": "rgba(0, 211, 255, 1)",
                    "name": "Annotations & Alerts",
                    "type": "dashboard",
                }
            ]
        },
        "description": desc,
        "editable": True,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "links": [],
        "panels": panels,
        "refresh": "30s",
        "schemaVersion": 39,
        "tags": ["member-space", "monitoring", uid],
        "templating": {"list": variables},
        "time": {"from": "now-6h", "to": "now"},
        "timepicker": {},
        "timezone": "browser",
        "title": title,
        "uid": uid,
        "version": 1,
        "weekStart": "",
    }


def row(panel_id, title, y):
    return {
        "collapsed": False,
        "gridPos": {"h": 1, "w": 24, "x": 0, "y": y},
        "id": panel_id,
        "panels": [],
        "title": title,
        "type": "row",
    }


VARS_COMMON = [
    var("env", "环境", "label_values(up, env)"),
    var("node", "节点", 'label_values(up{env="$env"}, node)', multi=True, include_all=True, current_all=True),
]

# ---------------- 主机面板 ----------------
host_panels = [
    row(100, "主机资源", 0),
    ts(
        1,
        "CPU 使用率",
        [target('100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle",env="$env",node=~"$node"}[$__rate_interval])) * 100)', "{{instance}}")],
        {"h": 8, "w": 8, "x": 0, "y": 1},
        "percent",
        "1 - idle 占比；按 instance 聚合，阈值 70% 橙、85% 红。",
    ),
    ts(
        2,
        "内存使用率",
        [target('100 * (1 - node_memory_MemAvailable_bytes{env="$env",node=~"$node"} / node_memory_MemTotal_bytes{env="$env",node=~"$node"})', "{{instance}}")],
        {"h": 8, "w": 8, "x": 8, "y": 1},
        "percent",
        "MemAvailable / MemTotal，含 page cache 可回收部分。",
    ),
    ts(
        3,
        "磁盘使用率",
        [target('100 * (1 - node_filesystem_avail_bytes{env="$env",node=~"$node",fstype=~"ext4|xfs"} / node_filesystem_size_bytes{env="$env",node=~"$node",fstype=~"ext4|xfs"})', "{{instance}} {{mountpoint}}")],
        {"h": 8, "w": 8, "x": 16, "y": 1},
        "percent",
        "只统计 ext4/xfs 业务文件系统，tmpfs/overlay 噪声已排除。",
    ),
    ts(
        4,
        "inode 使用率",
        [target('100 * (1 - node_filesystem_files_free{env="$env",node=~"$node",fstype=~"ext4|xfs"} / node_filesystem_files{env="$env",node=~"$node",fstype=~"ext4|xfs"})', "{{instance}} {{mountpoint}}")],
        {"h": 8, "w": 8, "x": 0, "y": 9},
        "percent",
        "磁盘还有空间但 inode 耗尽同样是故障，单独看一条线。",
    ),
    ts(
        5,
        "系统负载（1/5/15 分钟）",
        [
            target('node_load1{env="$env",node=~"$node"}', "{{instance}} load1", "A"),
            target('node_load5{env="$env",node=~"$node"}', "{{instance}} load5", "B"),
            target('node_load15{env="$env",node=~"$node"}', "{{instance}} load15", "C"),
        ],
        {"h": 8, "w": 8, "x": 8, "y": 9},
        "short",
        "负载要和 CPU 核数对比看；本面板不除核数，保留绝对值。",
    ),
    ts(
        6,
        "容器重启次数（近 1 小时）",
        [target('changes(container_start_time_seconds{name=~".+",env="$env",node=~"$node"}[1h])', "{{name}}")],
        {"h": 8, "w": 8, "x": 16, "y": 9},
        "short",
        "cAdvisor 的 container_start_time_seconds 变化次数；稳定容器应为 0。",
        fill=30,
    ),
    row(101, "网络", 17),
    ts(
        7,
        "网络流量（接收 / 发送）",
        [
            target('rate(node_network_receive_bytes_total{device!~"lo|veth.*|docker.*",env="$env",node=~"$node"}[$__rate_interval])', "{{instance}} {{device}} 接收", "A"),
            target('rate(node_network_transmit_bytes_total{device!~"lo|veth.*|docker.*",env="$env",node=~"$node"}[$__rate_interval])', "{{instance}} {{device}} 发送", "B"),
        ],
        {"h": 8, "w": 16, "x": 0, "y": 18},
        "Bps",
        "排除 lo 与 veth/docker 虚拟网卡，只看业务网卡。",
        fill=20,
    ),
    stat(
        8,
        "抓取目标健康（up，按 job）",
        'sum by (job) (up{job=~"node|cadvisor|postgres|redis",env="$env"})',
        {"h": 8, "w": 8, "x": 16, "y": 18},
        "short",
        "每个 job 的健康目标数；掉到 0 表示该类型采集全断。",
        legend="{{job}}",
        thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
    ),
]

# ---------------- PostgreSQL 面板 ----------------
pg_panels = [
    row(200, "连接与负载", 0),
    ts(
        1,
        "连接数占 max_connections 比例",
        [target('100 * sum by (instance) (pg_stat_database_numbackends{env="$env"}) / max by (instance) (pg_settings_max_connections{env="$env"})', "{{instance}}")],
        {"h": 8, "w": 8, "x": 0, "y": 1},
        "percent",
        "所有库的 backend 之和 / max_connections；到 100% 会拒绝新连接。",
    ),
    ts(
        2,
        "TPS（提交 + 回滚）",
        [target('sum by (instance) (rate(pg_stat_database_xact_commit{env="$env"}[$__rate_interval])) + sum by (instance) (rate(pg_stat_database_xact_rollback{env="$env"}[$__rate_interval]))', "{{instance}}")],
        {"h": 8, "w": 8, "x": 8, "y": 1},
        "reqps",
        "每秒事务数，含回滚；回滚占比升高通常意味着应用侧报错。",
        fill=20,
    ),
    stat(
        3,
        "慢查询数（> 1s 的活跃查询）",
        'max by (instance) (pg_slow_queries{env="$env"})',
        {"h": 8, "w": 8, "x": 16, "y": 1},
        "short",
        "postgres_exporter 自定义查询 pg_slow_queries：执行超过 1 秒仍在跑的客户端查询。",
        thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 3}, {"color": "red", "value": 10}],
    ),
    row(201, "复制与锁", 9),
    ts(
        4,
        "复制延迟（字节）",
        [target('max by (instance) (pg_replication_lag_bytes{env="$env"})', "{{instance}}")],
        {"h": 8, "w": 8, "x": 0, "y": 10},
        "bytes",
        "pg_wal_lsn_diff(主库当前 LSN, 备库 replay LSN)；无从库时为 0。",
    ),
    stat(
        5,
        "死锁数（近 1 小时）",
        'sum by (instance) (increase(pg_stat_database_deadlocks{env="$env"}[1h]))',
        {"h": 8, "w": 8, "x": 8, "y": 10},
        "short",
        "pg_stat_database_deadlocks 的 1 小时增量；非 0 需要看具体 SQL。",
        thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}],
    ),
    stat(
        6,
        "数据库可达性",
        'up{job="postgres",env="$env"}',
        {"h": 8, "w": 8, "x": 16, "y": 10},
        "short",
        "exporter 抓取是否成功（1=正常）；为 0 时其余面板会一起断线。",
        legend="{{instance}}",
        thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
    ),
    row(202, "膨胀与容量", 18),
    table(
        7,
        "膨胀最严重的前 10 张表",
        'topk(10, pg_table_dead_ratio{env="$env"})',
        {"h": 9, "w": 12, "x": 0, "y": 19},
        "按死元组占比（n_dead_tup / (n_dead_tup + n_live_tup)）排序，取前 10；ratio 越高 VACUUM 收益越大。",
        sort_field="ratio",
        overrides=[
            {
                "matcher": {"id": "byName", "options": "total_bytes"},
                "properties": [{"id": "unit", "value": "bytes"}],
            },
            {
                "matcher": {"id": "byName", "options": "ratio"},
                "properties": [
                    {"id": "unit", "value": "percent"},
                    {
                        "id": "custom.cellOptions",
                        "value": {"type": "color-background", "mode": "gradient"},
                    },
                ],
            },
        ],
    ),
    ts(
        8,
        "数据库磁盘占用",
        [target('sum by (datname) (pg_database_size_bytes{env="$env"})', "{{datname}}")],
        {"h": 9, "w": 12, "x": 12, "y": 19},
        "bytes",
        "pg_database_size_bytes 按库聚合；增长拐点用来对齐发布/批量导入。",
        fill=20,
    ),
]

# ---------------- Redis 面板 ----------------
redis_panels = [
    row(300, "内存与连接", 0),
    ts(
        1,
        "内存使用率（占 maxmemory）",
        [target('100 * redis_memory_used_bytes{env="$env"} / redis_memory_max_bytes{env="$env"}', "{{instance}}")],
        {"h": 8, "w": 8, "x": 0, "y": 1},
        "percent",
        "used_memory / maxmemory；配置了 maxmemory 后到 100% 就会开始淘汰 key。",
    ),
    ts(
        2,
        "缓存命中率",
        [target('100 * rate(redis_keyspace_hits_total{env="$env"}[$__rate_interval]) / (rate(redis_keyspace_hits_total{env="$env"}[$__rate_interval]) + rate(redis_keyspace_misses_total{env="$env"}[$__rate_interval]))', "{{instance}}")],
        {"h": 8, "w": 8, "x": 8, "y": 1},
        "percent",
        "hits / (hits + misses)；掉到 80% 以下一般意味着缓存穿透或 key 设计问题。",
        fill=20,
    ),
    stat(
        3,
        "连接数",
        'sum by (instance) (redis_connected_clients{env="$env"})',
        {"h": 8, "w": 8, "x": 16, "y": 1},
        "short",
        "connected_clients；连接数暴涨常见于客户端没复用连接池。",
        legend="{{instance}}",
        graph="line",
    ),
    row(301, "淘汰与健康", 9),
    ts(
        4,
        "每秒淘汰 key（evicted_keys）",
        [target('rate(redis_evicted_keys_total{env="$env"}[$__rate_interval])', "{{instance}}")],
        {"h": 8, "w": 8, "x": 0, "y": 10},
        "ops",
        "evicted_keys 的每秒增量；只要持续 > 0 就说明 maxmemory 不够或 TTL 设计有问题。",
        fill=30,
    ),
    ts(
        5,
        "内存用量明细",
        [
            target('redis_memory_used_bytes{env="$env"}', "{{instance}} used", "A"),
            target('redis_memory_max_bytes{env="$env"}', "{{instance}} maxmemory", "B"),
        ],
        {"h": 8, "w": 8, "x": 8, "y": 10},
        "bytes",
        "used 与 maxmemory 两条线对照看，比百分比更早发现余量不足。",
    ),
    stat(
        6,
        "Redis 可达性",
        'up{job="redis",env="$env"}',
        {"h": 8, "w": 8, "x": 16, "y": 10},
        "short",
        "redis_exporter 抓取是否成功（1=正常）。",
        legend="{{instance}}",
        thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
    ),
]

dashboards = {
    "host-overview.json": dash(
        "host-overview",
        "会员空间平台 · 主机总览",
        host_panels,
        VARS_COMMON,
        "主机资源、网络与容器重启；变量 env / node 来自 Prometheus 标签，节点清单改 inventory 后自动出现。",
    ),
    "postgres-overview.json": dash(
        "postgres-overview",
        "会员空间平台 · PostgreSQL",
        pg_panels,
        VARS_COMMON,
        "连接、TPS、慢查询、复制延迟、死锁、膨胀 Top10 与磁盘占用；数据由只读 monitor 账号的 postgres_exporter 提供。",
    ),
    "redis-overview.json": dash(
        "redis-overview",
        "会员空间平台 · Redis",
        redis_panels,
        VARS_COMMON,
        "内存、命中率、连接数与淘汰速率；用于盯缓存层是否在悄悄降级。",
    ),
}

for name, doc in dashboards.items():
    (OUT / name).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {name}: {len(doc['panels'])} panels")
