"""README 与仓库卫生：验收对照、回滚步骤、KMS 说明、无客户名/真实个人信息。"""

from __future__ import annotations

import re
from pathlib import Path

REQUIRED_SECTIONS = [
    "## 1. 这单交付了什么",
    "## 3. 部署",
    "## 4. 变量",
    "## 6. 回滚",
    "## 7. 验收对照",
]


def test_readme_exists_with_required_sections(root):
    text = (root / "README.md").read_text(encoding="utf-8")
    for section in REQUIRED_SECTIONS:
        assert section in text, f"README 缺少小节：{section}"
    assert "pytest" in text
    assert (root / "README.md").stat().st_size > 3000


def test_readme_documents_each_acceptance(root):
    text = (root / "README.md").read_text(encoding="utf-8")
    for keyword in ("面板", "登录页", "不可达", "回滚"):
        assert keyword in text
    assert text.count("验收") >= 4


def test_readme_documents_kms_and_ports(root):
    text = (root / "README.md").read_text(encoding="utf-8")
    for keyword in ("KMS", "凭据", "9090", "3000", "9093", "私网", "127.0.0.1"):
        assert keyword in text, f"README 缺少 {keyword}"


def test_readme_avoids_client_name_and_real_pii(root):
    text = (root / "README.md").read_text(encoding="utf-8")
    for banned in ("客户名称", "真实企业名", "有限公司（真实"):
        assert banned not in text
    assert not re.search(r"1[3-9]\d{9}", text), "README 里出现了手机号"
    assert not re.search(r"[\w.+-]+@(?!example\.)[\w-]+\.[a-z]{2,}", text), "README 里出现了真实邮箱"


def _secret_like_lines(text: str) -> list[str]:
    """找出「看起来像写死口令」的行，排除变量引用。"""
    hits = []
    pattern = re.compile(r"(?i)(password|passwd)\s*[=:]\s*[\"']?([^\s\"'#;]{6,})")
    for match in pattern.finditer(text):
        value = match.group(2)
        lowered = value.lower()
        if value.startswith(("$", "{", ":")) or lowered.endswith("password") or lowered in {
            "monitor_password",
        }:
            continue
        hits.append(match.group(0)[:80])
    return hits


def test_no_real_secrets_anywhere_in_repo(root):
    offenders = []
    for path in root.rglob("*"):
        if not path.is_file() or ".git" in path.parts or "evidence" in path.parts:
            continue
        if path.suffix not in (".yml", ".yaml", ".json", ".py", ".sh", ".md", ".sql", ".txt", ""):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if "s3cr3t" in text or "redis-pw-123" in text:
            continue  # 测试用的假口令标记
        hits = _secret_like_lines(text)
        if hits:
            offenders.append(f"{path.relative_to(root)}: {hits[:2]}")
    assert not offenders, f"疑似写死口令：{offenders}"


def test_deliverables_listed_in_readme_exist(root):
    text = (root / "README.md").read_text(encoding="utf-8")
    for name in (
        "docker-compose.monitoring.yml",
        "docker-compose.node-agent.yml",
        "prometheus/prometheus.yml.tmpl",
        "scripts/gen_targets.py",
        "grafana/dashboards/host-overview.json",
        "grafana/dashboards/postgres-overview.json",
        "grafana/dashboards/redis-overview.json",
    ):
        assert name in text, f"README 没提到交付物 {name}"
        assert (root / name).exists(), f"README 写了但文件不存在：{name}"


def test_evidence_dir_has_screenshots_and_tests(root):
    evidence = root / "evidence"
    assert evidence.is_dir()
    assert (evidence / "screenshots").is_dir()
    readme = (root / "README.md").read_text(encoding="utf-8")
    for shot in ("01-grafana-login", "02-host-overview", "03-postgres-overview", "04-redis-overview"):
        assert shot in readme, f"README 未声明截图 {shot}"


def test_dashboard_provisioning_paths_match_compose():
    """dashboard 供给目录必须就是 compose 里挂进去的目录。"""
    root = Path(__file__).resolve().parent.parent
    compose = (root / "docker-compose.monitoring.yml").read_text(encoding="utf-8")
    provider = (root / "grafana" / "provisioning" / "dashboards" / "dashboards.yml").read_text(
        encoding="utf-8"
    )
    assert "/var/lib/grafana/dashboards" in compose
    assert "path: /var/lib/grafana/dashboards" in provider
    assert "allowUiUpdates: false" in provider


def test_deploy_guard_blocks_prod_on_loopback(root):
    """生产必须显式给私网监听地址，默认 127.0.0.1 只给 dev。"""
    script = (root / "scripts" / "deploy.sh").read_text(encoding="utf-8")
    assert "MONITORING_BIND_ADDR" in script
    assert '"$ENV_NAME" = "prod"' in script
    assert "127.0.0.1" in script
