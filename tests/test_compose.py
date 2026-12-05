"""compose 编排的静态护栏：端口只绑私网、Grafana 安全开关、保留期、凭据来源。"""

from __future__ import annotations

import re


def _services(compose: dict) -> dict:
    return compose["services"]


def test_compose_has_all_required_components(yaml_doc):
    compose = yaml_doc("docker-compose.monitoring.yml")
    services = _services(compose)
    for name in ("prometheus", "alertmanager", "grafana", "postgres_exporter", "redis_exporter"):
        assert name in services, f"缺少服务 {name}"
    agent = yaml_doc("docker-compose.node-agent.yml")["services"]
    for name in ("node_exporter", "cadvisor"):
        assert name in agent, f"应用节点缺少 {name}"


def test_prometheus_retention_is_30_days(yaml_doc):
    compose = yaml_doc("docker-compose.monitoring.yml")
    command = compose["services"]["prometheus"]["command"]
    assert any("--storage.tsdb.retention.time=${MONITORING_RETENTION_DAYS:-30}d" == c for c in command)
    assert "--web.enable-lifecycle" in command


def test_all_published_ports_bind_private_address(yaml_doc):
    """任何 publish 的主机侧地址都不能是 0.0.0.0 / 空（空等于全网卡）。"""
    for path in ("docker-compose.monitoring.yml", "docker-compose.node-agent.yml"):
        compose = yaml_doc(path)
        for name, svc in _services(compose).items():
            for mapping in svc.get("ports", []):
                assert isinstance(mapping, str), f"{path}:{name} 端口请用 host:container 字符串"
                host_side = mapping.rsplit(":", 1)[0]
                assert host_side.startswith("${"), f"{path}:{name} 端口 {mapping} 必须用变量限制绑定地址"
                assert "MONITORING_BIND_ADDR" in host_side or "NODE_AGENT_BIND_ADDR" in host_side, (
                    f"{path}:{name} 端口 {mapping} 的绑定地址变量不对"
                )
                assert "0.0.0.0" not in mapping, f"{path}:{name} 端口 {mapping} 绑定了全网卡"


def test_bind_address_defaults_to_loopback(yaml_doc):
    for path in ("docker-compose.monitoring.yml", "docker-compose.node-agent.yml"):
        compose = yaml_doc(path)
        for name, svc in _services(compose).items():
            for mapping in svc.get("ports", []):
                assert ":-127.0.0.1}" in mapping, (
                    f"{path}:{name} 的 {mapping} 默认值必须是 127.0.0.1，"
                    "否则运维忘配变量时就直接对公网开放了"
                )


def test_grafana_security_switches(yaml_doc):
    compose = yaml_doc("docker-compose.monitoring.yml")
    env = compose["services"]["grafana"]["environment"]
    assert env["GF_AUTH_ANONYMOUS_ENABLED"] == "false"
    assert env["GF_USERS_ALLOW_SIGN_UP"] == "false"
    assert env["GF_AUTH_BASIC_ENABLED"] == "true"
    assert env["GF_AUTH_DISABLE_LOGIN_FORM"] == "false"
    assert env["GF_USERS_ALLOW_ORG_CREATE"] == "false"
    # 管理员口令必须来自环境变量插值，不能写死
    assert env["GF_SECURITY_ADMIN_PASSWORD"].startswith("${GRAFANA_ADMIN_PASSWORD")
    assert ":" in env["GF_SECURITY_ADMIN_PASSWORD"], "缺少 :? 校验，变量缺失时应直接部署失败"


def test_grafana_mounts_provisioning_and_dashboards(yaml_doc):
    compose = yaml_doc("docker-compose.monitoring.yml")
    volumes = compose["services"]["grafana"]["volumes"]
    joined = " ".join(volumes)
    assert "./grafana/provisioning:/etc/grafana/provisioning" in joined
    assert "./grafana/dashboards:/var/lib/grafana/dashboards" in joined


def test_database_exporters_use_readonly_monitor(yaml_doc, root):
    compose = yaml_doc("docker-compose.monitoring.yml")
    dsn = compose["services"]["postgres_exporter"]["environment"]["DATA_SOURCE_NAME"]
    assert dsn.startswith("${PG_MONITOR_DSN"), "postgres_exporter 的 DSN 必须由部署脚本注入"
    env_example = (root / ".env.example").read_text(encoding="utf-8")
    assert "PG_MONITOR_USER=monitor" in env_example, "默认账号必须是只读 monitor"
    queries = (yaml_doc("exporters/postgres/queries.yaml"))
    for name, spec in queries.items():
        sql = spec["query"]
        assert re.search(r"^\s*SELECT", sql.strip(), re.IGNORECASE), f"{name} 必须是只读 SELECT"
        assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE)\b", sql, re.IGNORECASE), (
            f"{name} 里出现了写语句"
        )


def test_cadvisor_is_the_only_privileged_service(yaml_doc):
    privileged = []
    for path in ("docker-compose.monitoring.yml", "docker-compose.node-agent.yml", "docker-compose.demo.yml"):
        compose = yaml_doc(path)
        for name, svc in _services(compose).items():
            if svc.get("privileged"):
                privileged.append(name)
    assert privileged == ["cadvisor"], f"只有 cAdvisor 需要 privileged，实际：{privileged}"


def test_demo_overlay_does_not_initdb_the_psql_variable_sql(yaml_doc):
    """01-monitor-role.sql 用 psql 变量注入口令，塞进 initdb 会语法错误并让整个初始化中断。"""
    compose = yaml_doc("docker-compose.demo.yml")
    mounts = " ".join(compose["services"]["postgres"]["volumes"])
    assert "01-monitor-role.sql" not in mounts, "角色 SQL 必须由 deploy.sh 用 psql -v 执行"
    assert "02-demo-schema.sql" in mounts, "演示库结构应该由 initdb 建好"


def test_cadvisor_docker_root_is_configurable(yaml_doc):
    compose = yaml_doc("docker-compose.node-agent.yml")
    volumes = " ".join(compose["services"]["cadvisor"]["volumes"])
    assert "${DOCKER_ROOT:-/var/lib/docker}:/var/lib/docker:ro" in volumes, (
        "宿主 Docker Root Dir 不在默认路径时要能改，否则 cAdvisor 读不到容器层"
    )


def test_no_literal_password_in_compose(root):
    from pathlib import Path

    for name in ("docker-compose.monitoring.yml", "docker-compose.node-agent.yml", "docker-compose.demo.yml"):
        text = (root / name).read_text(encoding="utf-8")
        for match in re.finditer(r"(?im)^\s*[A-Z0-9_]*(PASSWORD|SECRET|PASSWD)[A-Z0-9_]*\s*:\s*(\S+)", text):
            value = match.group(2)
            assert value.startswith("${") or value.startswith('"${'), (
                f"{name} 里出现了写死的口令：{match.group(0)[:60]}"
            )
