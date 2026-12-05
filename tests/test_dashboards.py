"""三个面板的结构与指标覆盖：变量、数据源、每个验收要求的面板都在。"""

from __future__ import annotations

import json

import pytest

DASHBOARDS = {
    "host-overview.json": {
        "uid": "host-overview",
        "required_metrics": [
            "node_cpu_seconds_total",
            "node_memory_MemAvailable_bytes",
            "node_filesystem_avail_bytes",
            "node_filesystem_files_free",
            "node_network_receive_bytes_total",
            "node_load1",
            "container_start_time_seconds",
        ],
        "required_titles": ["CPU", "内存", "磁盘", "inode", "网络", "负载", "容器重启"],
    },
    "postgres-overview.json": {
        "uid": "postgres-overview",
        "required_metrics": [
            "pg_stat_database_numbackends",
            "pg_settings_max_connections",
            "pg_stat_database_xact_commit",
            "pg_slow_queries",
            "pg_replication_lag_bytes",
            "pg_stat_database_deadlocks",
            "pg_table_bloat_dead_ratio",
            "pg_database_size_bytes",
        ],
        "required_titles": ["连接数", "TPS", "慢查询", "复制延迟", "死锁", "膨胀", "磁盘占用"],
    },
    "redis-overview.json": {
        "uid": "redis-overview",
        "required_metrics": [
            "redis_memory_used_bytes",
            "redis_memory_max_bytes",
            "redis_keyspace_hits_total",
            "redis_keyspace_misses_total",
            "redis_connected_clients",
            "redis_evicted_keys_total",
        ],
        "required_titles": ["内存", "命中率", "连接数", "淘汰"],
    },
}


def load(root, name):
    return json.loads((root / "grafana" / "dashboards" / name).read_text(encoding="utf-8"))


def all_exprs(doc):
    out = []
    for panel in doc.get("panels") or []:
        for target in panel.get("targets") or []:
            expr = target.get("expr")
            if expr:
                out.append(expr)
    return out


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_dashboard_identity_and_uid(root, name):
    doc = load(root, name)
    assert doc["uid"] == DASHBOARDS[name]["uid"]
    assert doc["title"]
    assert doc["panels"], "面板不能为空"
    assert doc["schemaVersion"] >= 36
    assert doc["time"] == {"from": "now-6h", "to": "now"}


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_every_panel_has_datasource_and_expr(root, name):
    doc = load(root, name)
    for panel in doc["panels"]:
        if panel["type"] == "row":
            continue
        assert panel["datasource"] == {"type": "prometheus", "uid": "prometheus-main"}
        assert panel["targets"], f"{panel['title']} 没有查询"
        for target in panel["targets"]:
            assert target["expr"], f"{panel['title']} 的查询为空"
            assert target["datasource"]["uid"] == "prometheus-main"


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_top_variables_env_and_node(root, name):
    doc = load(root, name)
    variables = {v["name"]: v for v in doc["templating"]["list"]}
    assert variables["env"]["type"] == "query"
    assert "label_values(up, env)" in variables["env"]["query"]["query"]
    node = variables["node"]
    assert node["multi"] is True and node["includeAll"] is True
    assert 'up{env="$env"}' in node["query"]["query"], "节点变量必须级联到环境变量"
    assert node["current"]["text"] == "All"


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_required_metrics_present(root, name):
    doc = load(root, name)
    blob = "\n".join(all_exprs(doc))
    for metric in DASHBOARDS[name]["required_metrics"]:
        assert metric in blob, f"{name} 缺少指标 {metric}"


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_required_panel_titles_present(root, name):
    doc = load(root, name)
    titles = [p["title"] for p in doc["panels"] if p["type"] != "row"]
    joined = " ".join(titles)
    for keyword in DASHBOARDS[name]["required_titles"]:
        assert keyword in joined, f"{name} 缺少「{keyword}」相关面板（现有：{titles}）"


@pytest.mark.parametrize("name", sorted(DASHBOARDS))
def test_all_queries_are_filtered_by_env(root, name):
    doc = load(root, name)
    for expr in all_exprs(doc):
        assert 'env="$env"' in expr, f"{name} 里这条查询没按环境过滤：{expr}"


def test_host_panel_uses_node_variable(root):
    doc = load(root, "host-overview.json")
    exprs = all_exprs(doc)
    with_node = [e for e in exprs if 'node=~"$node"' in e]
    assert len(with_node) >= 5, "主机面板的大部分查询都要能按节点筛选"


def test_postgres_top10_bloat_table(root):
    doc = load(root, "postgres-overview.json")
    tables = [p for p in doc["panels"] if p["type"] == "table"]
    assert tables, "膨胀 Top10 必须是表格面板"
    exprs = [t["expr"] for p in tables for t in p["targets"]]
    assert any("topk(10" in e and "pg_table_bloat_dead_ratio" in e for e in exprs), exprs
    table = [p for p in tables if "膨胀" in p["title"]][0]
    assert table["options"]["sortBy"][0]["desc"] is True


def test_units_and_thresholds(root):
    host = load(root, "host-overview.json")
    percent_panels = [p for p in host["panels"] if "使用率" in p["title"] and "inode" not in p["title"]]
    assert percent_panels
    for panel in percent_panels:
        assert panel["fieldConfig"]["defaults"]["unit"] == "percent"
        steps = panel["fieldConfig"]["defaults"]["thresholds"]["steps"]
        assert len(steps) >= 2


def test_custom_pg_metric_names_follow_key_column_convention(root):
    """postgres_exporter 把自定义查询导出成「键名_列名」，面板必须用对这套名字。"""
    import yaml

    queries = yaml.safe_load((root / "exporters" / "postgres" / "queries.yaml").read_text(encoding="utf-8"))
    exported = set()
    for key, spec in queries.items():
        for mapping in spec["metrics"]:
            for column, meta in mapping.items():
                if meta.get("usage") != "LABEL":
                    exported.add(f"{key}_{column}")
    for expected in ("pg_slow_queries", "pg_replication_lag_bytes", "pg_table_bloat_dead_ratio"):
        assert expected in exported, f"{expected} 不在导出集合里：{sorted(exported)}"
    blob = "\n".join(all_exprs(load(root, "postgres-overview.json")))
    for expected in ("pg_slow_queries", "pg_replication_lag_bytes", "pg_table_bloat_dead_ratio"):
        assert expected in blob, f"面板没有引用 {expected}"
    rules = (root / "prometheus" / "rules" / "postgres.rules.yml").read_text(encoding="utf-8")
    for expected in ("pg_slow_queries", "pg_table_bloat_dead_ratio"):
        assert expected in rules, f"告警规则没有引用 {expected}"


def test_redis_memory_panel_guards_zero_maxmemory(root):
    doc = load(root, "redis-overview.json")
    exprs = [e for e in all_exprs(doc) if "redis_memory_used_bytes" in e]
    assert exprs
    # 百分比面板：used / maxmemory
    ratio = [e for e in exprs if "redis_memory_max_bytes" in e and "/" in e]
    assert ratio, "内存使用率面板必须用 used / maxmemory 计算"
    # 同时有 used 与 maxmemory 两条原始曲线的对照面板，maxmemory=0 时也能看出真相
    detail = [e for e in exprs if "redis_memory_max_bytes" not in e]
    assert detail, "需要一条只画 used 的曲线，避免 maxmemory 未设置时百分比面板完全空白"
