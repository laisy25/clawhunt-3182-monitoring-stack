"""凭据渲染：KMS -> .env，缺凭据要硬失败，口令不回显、不落 git。"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path

TEMPLATE = """SCRAPE_INTERVAL=15s
MONITORING_RETENTION_DAYS=30
MONITORING_BIND_ADDR=127.0.0.1
GRAFANA_ADMIN_SECRET_NAME=/member-space/dev/monitoring/grafana-admin
PG_MONITOR_SECRET_NAME=/member-space/dev/monitoring/pg-monitor
REDIS_SECRET_NAME=/member-space/dev/monitoring/redis
ALERT_WEBHOOK_SECRET_NAME=/member-space/dev/monitoring/alert-webhook
GRAFANA_ADMIN_USER=admin
PG_MONITOR_USER=monitor
PG_MONITOR_DB=appdb
PG_MONITOR_HOST=postgres:5432
PG_MONITOR_SSLMODE=disable
REDIS_EXPORTER_ADDR=redis://redis-main:6379
ALERTMANAGER_TARGET=alertmanager:9093
"""

SECRETS = {
    "/member-space/dev/monitoring/grafana-admin": "s3cr3t-admin-pw",
    "/member-space/dev/monitoring/pg-monitor": "p@ss/word:with?chars",
    "/member-space/dev/monitoring/redis": "redis-pw-123",
    "/member-space/dev/monitoring/alert-webhook": "https://alerts.example.invalid/hook",
}


def _tpl(render_env) -> dict[str, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8") as fh:
        fh.write(TEMPLATE)
        path = fh.name
    try:
        return render_env.parse_env_file(path)
    finally:
        os.unlink(path)


def _env_provider(render_env, monkeypatch):
    for name, value in SECRETS.items():
        monkeypatch.setenv(render_env.env_var_for(name), value)
    return render_env.EnvProvider()


def test_env_var_name_is_predictable(render_env):
    assert render_env.env_var_for("/member-space/dev/monitoring/grafana-admin") == (
        "KMS_MEMBER_SPACE_DEV_MONITORING_GRAFANA_ADMIN"
    )


def test_env_provider_renders_all_secrets(render_env, monkeypatch):
    provider = _env_provider(render_env, monkeypatch)
    values = render_env.build_env(_tpl(render_env), provider, demo=False)
    assert values["GRAFANA_ADMIN_PASSWORD"] == "s3cr3t-admin-pw"
    assert values["REDIS_PASSWORD"] == "redis-pw-123"
    assert values["ALERT_WEBHOOK_URL"] == "https://alerts.example.invalid/hook"
    assert values["SCRAPE_INTERVAL"] == "15s"
    assert values["MONITORING_ENV"] == "dev"


def test_dsn_encodes_special_characters(render_env, monkeypatch):
    provider = _env_provider(render_env, monkeypatch)
    values = render_env.build_env(_tpl(render_env), provider, demo=False)
    dsn = values["PG_MONITOR_DSN"]
    assert dsn.startswith("postgresql://monitor:")
    assert "p%40ss%2Fword%3Awith%3Fchars" in dsn, dsn
    assert "@postgres:5432/appdb?sslmode=disable" in dsn


def test_missing_secret_fails_loudly(render_env, monkeypatch):
    for name in SECRETS:
        monkeypatch.delenv(render_env.env_var_for(name), raising=False)
    provider = render_env.EnvProvider()
    try:
        render_env.build_env(_tpl(render_env), provider, demo=False)
    except render_env.SecretError as exc:
        assert "未能取到" in str(exc)
        assert "s3cr3t-admin-pw" not in str(exc), "错误信息里不能带出口令"
    else:
        raise AssertionError("缺凭据时必须失败，不能渲染出空口令的 .env")


def test_file_provider(render_env, tmp_path, monkeypatch):
    for name in SECRETS:
        monkeypatch.delenv(render_env.env_var_for(name), raising=False)
    secret_file = tmp_path / "kms.json"
    secret_file.write_text(json.dumps({"secrets": SECRETS}), encoding="utf-8")
    provider = render_env.FileProvider(secret_file)
    values = render_env.build_env(_tpl(render_env), provider, demo=False)
    assert values["GRAFANA_ADMIN_PASSWORD"] == "s3cr3t-admin-pw"


def test_file_provider_missing_entry(render_env, tmp_path):
    secret_file = tmp_path / "kms.json"
    secret_file.write_text(json.dumps({"secrets": {}}), encoding="utf-8")
    provider = render_env.FileProvider(secret_file)
    try:
        provider.get("/member-space/dev/monitoring/grafana-admin")
    except render_env.SecretError as exc:
        assert "没有条目" in str(exc)
    else:
        raise AssertionError("缺失条目应报错")


def test_unknown_provider_rejected(render_env):
    try:
        render_env.build_provider("vault", None, None)
    except render_env.SecretError as exc:
        assert "未知凭据后端" in str(exc)
    else:
        raise AssertionError("未知后端应报错")


def test_env_file_written_with_0600(render_env, tmp_path):
    values = {"A": "1", "B": "2"}
    path = render_env.write_env_file(tmp_path / ".env", values)
    assert path.read_text(encoding="utf-8").startswith("# 由 scripts/render_env.py 生成")
    if os.name == "posix":
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == 0o600, oct(mode)


def test_demo_password_is_generated_only_in_demo_mode(render_env, monkeypatch):
    provider = _env_provider(render_env, monkeypatch)
    prod_values = render_env.build_env(_tpl(render_env), provider, demo=False)
    assert "DEMO_POSTGRES_PASSWORD" not in prod_values
    demo_values = render_env.build_env(_tpl(render_env), provider, demo=True)
    assert len(demo_values["DEMO_POSTGRES_PASSWORD"]) >= 16


def test_cli_reports_failure_without_secrets(render_env, tmp_path, monkeypatch, capsys):
    for name in SECRETS:
        monkeypatch.delenv(render_env.env_var_for(name), raising=False)
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE, encoding="utf-8")
    code = render_env.main(
        ["--provider", "env", "--template", str(template), "--out", str(tmp_path / ".env")]
    )
    assert code == 2
    assert "凭据渲染失败" in capsys.readouterr().err
    assert not (tmp_path / ".env").exists()


def test_cli_masks_secrets_in_stdout(render_env, tmp_path, monkeypatch, capsys):
    _env_provider(render_env, monkeypatch)
    template = tmp_path / ".env.example"
    template.write_text(TEMPLATE, encoding="utf-8")
    out = tmp_path / ".env"
    assert render_env.main(["--provider", "env", "--template", str(template), "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    for value in SECRETS.values():
        if value.startswith("http"):
            continue
        assert value not in printed, f"stdout 泄露了口令：{value}"
    assert "值不回显" in printed


def test_gitignore_covers_env_and_generated(root):
    text = (root / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", "prometheus/generated/", "alertmanager/generated/"):
        assert pattern in text, f".gitignore 缺少 {pattern}"


def test_no_env_file_committed(root):
    assert not (root / ".env").exists(), "仓库里不应出现真实 .env"


def test_env_example_has_no_secret_values(root):
    text = (root / ".env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("GRAFANA_ADMIN_PASSWORD=") or line.startswith("PG_MONITOR_PASSWORD="):
            raise AssertionError(f".env.example 不应包含口令变量：{line}")
    assert "GRAFANA_ADMIN_SECRET_NAME=" in text
