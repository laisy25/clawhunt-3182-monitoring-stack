"""模板渲染：抓取间隔、告警出口、占位符残留、CLI 端到端。"""

from __future__ import annotations

import re

import yaml


def _fields(interval="15s", env="dev", target="alertmanager:9093", webhook="http://127.0.0.1:9099/alerts"):
    return {
        "SCRAPE_INTERVAL": interval,
        "MONITORING_ENV": env,
        "ALERTMANAGER_TARGET": target,
        "ALERT_WEBHOOK_URL": webhook,
    }


def test_default_scrape_interval_is_15s(render_config):
    fields = render_config.resolve({})
    assert fields["SCRAPE_INTERVAL"] == "15s"
    assert fields["MONITORING_ENV"] == "dev"


def test_env_file_overrides_interval(render_config):
    fields = render_config.resolve({"SCRAPE_INTERVAL": "30s", "MONITORING_ENV": "prod"})
    assert fields["SCRAPE_INTERVAL"] == "30s"
    assert fields["MONITORING_ENV"] == "prod"


def test_invalid_interval_rejected(render_config):
    try:
        render_config.resolve({"SCRAPE_INTERVAL": "15"})
    except ValueError as exc:
        assert "SCRAPE_INTERVAL" in str(exc)
    else:
        raise AssertionError("非法间隔应报错")


def test_leftover_placeholder_rejected(render_config):
    try:
        render_config.render("global:\n  scrape_interval: __SCRAPE_INTERVAL__\n", {"MONITORING_ENV": "dev"})
    except ValueError as exc:
        assert "未替换" in str(exc)
    else:
        raise AssertionError("残留占位符应报错")


def test_rendered_prometheus_keeps_required_jobs(render_config, root):
    tpl = (root / "prometheus" / "prometheus.yml.tmpl").read_text(encoding="utf-8")
    text = render_config.render(tpl, _fields())
    doc = render_config.validate_prometheus(text, _fields())
    jobs = [j["job_name"] for j in doc["scrape_configs"]]
    assert jobs == ["prometheus", "node", "cadvisor", "postgres", "redis"]
    assert doc["global"]["scrape_interval"] == "15s"
    assert doc["global"]["external_labels"]["env"] == "dev"
    # 只允许 __name__ 这类 Prometheus 内置标签，不允许残留模板占位符
    assert not re.search(r"__[A-Z0-9_]+__", text), "渲染结果里还有占位符"


def test_rendered_prometheus_uses_file_sd(render_config, root):
    tpl = (root / "prometheus" / "prometheus.yml.tmpl").read_text(encoding="utf-8")
    doc = yaml.safe_load(render_config.render(tpl, _fields()))
    for job in doc["scrape_configs"][1:]:
        assert job["file_sd_configs"], f"{job['job_name']} 应该走 file_sd，目标只由节点清单生成"
        assert not job.get("static_configs")


def test_rendered_alertmanager_injects_webhook(render_config, root):
    tpl = (root / "alertmanager" / "alertmanager.yml.tmpl").read_text(encoding="utf-8")
    text = render_config.render(tpl, _fields(webhook="https://alerts.example.invalid/hook"))
    doc = yaml.safe_load(text)
    receivers = {r["name"]: r for r in doc["receivers"]}
    assert receivers["platform-webhook"]["webhook_configs"][0]["url"] == "https://alerts.example.invalid/hook"
    assert doc["route"]["group_by"] == ["alertname", "env", "instance"]
    assert doc["inhibit_rules"][0]["equal"] == ["env", "node"]


def test_render_cli_end_to_end(render_config, root, tmp_path):
    tree = tmp_path / "repo"
    (tree / "prometheus").mkdir(parents=True)
    (tree / "alertmanager").mkdir(parents=True)
    (tree / "prometheus" / "prometheus.yml.tmpl").write_text(
        (root / "prometheus" / "prometheus.yml.tmpl").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tree / "alertmanager" / "alertmanager.yml.tmpl").write_text(
        (root / "alertmanager" / "alertmanager.yml.tmpl").read_text(encoding="utf-8"), encoding="utf-8"
    )
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SCRAPE_INTERVAL=15s\nMONITORING_ENV=dev\nALERTMANAGER_TARGET=alertmanager:9093\n"
        "ALERT_WEBHOOK_URL=http://127.0.0.1:9099/alerts\n",
        encoding="utf-8",
    )
    code = render_config.main(["--env-file", str(env_file), "--out-dir", str(tree)])
    assert code == 0
    generated = tree / "prometheus" / "generated" / "prometheus.yml"
    assert generated.exists()
    assert "scrape_interval: 15s" in generated.read_text(encoding="utf-8")
    assert (tree / "alertmanager" / "generated" / "alertmanager.yml").exists()


def test_render_cli_requires_webhook(render_config, root, tmp_path):
    tree = tmp_path / "repo"
    (tree / "prometheus").mkdir(parents=True)
    (tree / "alertmanager").mkdir(parents=True)
    (tree / "prometheus" / "prometheus.yml.tmpl").write_text(
        (root / "prometheus" / "prometheus.yml.tmpl").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tree / "alertmanager" / "alertmanager.yml.tmpl").write_text(
        (root / "alertmanager" / "alertmanager.yml.tmpl").read_text(encoding="utf-8"), encoding="utf-8"
    )
    env_file = tmp_path / ".env"
    env_file.write_text("SCRAPE_INTERVAL=15s\nMONITORING_ENV=dev\n", encoding="utf-8")
    assert render_config.main(["--env-file", str(env_file), "--out-dir", str(tree)]) == 2


def test_rule_files_are_well_formed(root):
    alerts = []
    for path in sorted((root / "prometheus" / "rules").glob("*.rules.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert doc["groups"], f"{path} 没有 groups"
        for group in doc["groups"]:
            assert group["name"]
            for rule in group["rules"]:
                assert rule["alert"], f"{path} 缺少 alert 名"
                assert rule["expr"], f"{path}:{rule['alert']} 缺少 expr"
                assert rule["expr"].count("(") == rule["expr"].count(")"), (
                    f"{path}:{rule['alert']} 括号不配对"
                )
                assert rule["labels"]["severity"] in ("warning", "critical")
                assert rule["annotations"]["summary"]
                alerts.append(rule["alert"])
    assert len(alerts) >= 12, f"告警规则太少：{alerts}"
    for expected in ("HostDown", "HostHighCpu", "HostDiskAlmostFull", "ContainerRestarted",
                     "PostgresConnectionsHigh", "PostgresReplicationLagHigh", "PostgresDeadlocks",
                     "PostgresTableBloatHigh", "RedisMemoryHigh", "RedisEvictions"):
        assert expected in alerts, f"缺少告警 {expected}"
