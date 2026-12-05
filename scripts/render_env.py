#!/usr/bin/env python3
"""从凭据服务（KMS）取口令，渲染出容器用的 .env。

仓库里只有「条目名」，没有口令本身：
    GRAFANA_ADMIN_SECRET_NAME=/member-space/dev/monitoring/grafana-admin
    PG_MONITOR_SECRET_NAME=/member-space/dev/monitoring/pg-monitor
    REDIS_SECRET_NAME=/member-space/dev/monitoring/redis
    ALERT_WEBHOOK_SECRET_NAME=/member-space/dev/monitoring/alert-webhook

支持的凭据后端（--provider）：
    env   ：从环境变量读，变量名 = KMS_ + 条目名去掉开头 / 后大写并替换 / - . 为 _
            （例如 /member-space/dev/monitoring/grafana-admin
              -> KMS_MEMBER_SPACE_DEV_MONITORING_GRAFANA_ADMIN）
    file  ：从一个 0600 的 JSON 读（本地/离线环境），格式 {"<条目名>": "<口令>"}
    aws   ：AWS Secrets Manager（boto3），SecretId 就是条目名

输出 .env 权限 0600、已被 .gitignore 忽略；stdout 只打印条目名与长度，绝不打口令。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import stat
import sys
from pathlib import Path
from urllib.parse import quote

SECRET_ENV_KEYS = {
    "GRAFANA_ADMIN_PASSWORD": "GRAFANA_ADMIN_SECRET_NAME",
    "PG_MONITOR_PASSWORD": "PG_MONITOR_SECRET_NAME",
    "REDIS_PASSWORD": "REDIS_SECRET_NAME",
    "ALERT_WEBHOOK_URL": "ALERT_WEBHOOK_SECRET_NAME",
}


class SecretError(RuntimeError):
    """凭据缺失或后端不可用。"""


def env_var_for(secret_name: str) -> str:
    cleaned = secret_name.strip().lstrip("/")
    return "KMS_" + re.sub(r"[^A-Za-z0-9]+", "_", cleaned).upper()


class EnvProvider:
    name = "env"

    def get(self, secret_name: str) -> str:
        key = env_var_for(secret_name)
        value = os.environ.get(key, "")
        if not value:
            raise SecretError(f"环境变量 {key} 为空（条目 {secret_name}）")
        return value


class FileProvider:
    name = "file"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def get(self, secret_name: str) -> str:
        if not self.path.exists():
            raise SecretError(f"凭据文件不存在：{self.path}")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        secrets_map = data.get("secrets", data)
        value = secrets_map.get(secret_name, "")
        if not value:
            raise SecretError(f"凭据文件里没有条目 {secret_name}")
        return str(value)


class AwsProvider:
    name = "aws"

    def __init__(self, region: str | None = None):
        try:
            import boto3  # type: ignore
        except ImportError as exc:  # pragma: no cover - 仅在真云环境走这条
            raise SecretError("未安装 boto3，无法使用 aws 后端") from exc
        self.client = boto3.client("secretsmanager", region_name=region)

    def get(self, secret_name: str) -> str:  # pragma: no cover - 需要真实云账号
        resp = self.client.get_secret_value(SecretId=secret_name)
        return resp.get("SecretString") or ""


def build_provider(kind: str, file_path: str | None, region: str | None):
    if kind == "env":
        return EnvProvider()
    if kind == "file":
        if not file_path:
            raise SecretError("file 后端需要 --secret-file")
        return FileProvider(file_path)
    if kind == "aws":
        return AwsProvider(region)
    raise SecretError(f"未知凭据后端：{kind}")


def parse_env_file(path: str | Path) -> dict[str, str]:
    data: dict[str, str] = {}
    p = Path(path)
    if not p.exists():
        return data
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip()
    return data


def dsn(user: str, password: str, host: str, database: str, sslmode: str) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}/{quote(database, safe='')}?sslmode={sslmode}"
    )


def build_env(
    tpl: dict[str, str],
    provider,
    demo: bool,
    demo_seed_password: str | None = None,
) -> dict[str, str]:
    out: dict[str, str] = {}
    # 非敏感配置直接沿用 .env.example
    for key, value in tpl.items():
        if key.endswith("_SECRET_NAME"):
            out[key] = value
            continue
        out[key] = value
    out.setdefault("MONITORING_ENV", os.environ.get("MONITORING_ENV", "dev"))

    resolved: dict[str, str] = {}
    missing: list[str] = []
    for env_key, secret_key in SECRET_ENV_KEYS.items():
        secret_name = tpl.get(secret_key, "")
        if not secret_name:
            missing.append(secret_key)
            continue
        try:
            resolved[env_key] = provider.get(secret_name)
        except SecretError as exc:
            missing.append(f"{secret_name}（{exc}）")

    if missing:
        raise SecretError("以下凭据未能取到：" + "；".join(missing))

    for env_key, value in resolved.items():
        if "\n" in value or "\r" in value:
            raise SecretError(f"{env_key} 含换行，拒绝写入 .env")
        out[env_key] = value

    host = out.get("PG_MONITOR_HOST", "postgres:5432")
    database = out.get("PG_MONITOR_DB", "appdb")
    user = out.get("PG_MONITOR_USER", "monitor")
    sslmode = out.get("PG_MONITOR_SSLMODE", "disable")
    out["PG_MONITOR_DSN"] = dsn(user, out["PG_MONITOR_PASSWORD"], host, database, sslmode)

    out["DEMO_POSTGRES_PASSWORD"] = demo_seed_password or secrets.token_urlsafe(18)
    if not demo:
        out.pop("DEMO_POSTGRES_PASSWORD", None)
    return out


def write_env_file(path: str | Path, values: dict[str, str]) -> Path:
    p = Path(path)
    lines = ["# 由 scripts/render_env.py 生成，含口令，勿提交", ""]
    for key in sorted(values):
        lines.append(f"{key}={values[key]}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:  # Windows 上没有 POSIX 权限位，跳过
        p.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:  # pragma: no cover
        pass
    return p


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从凭据服务渲染部署用 .env")
    parser.add_argument("--provider", default="env", choices=["env", "file", "aws"])
    parser.add_argument("--secret-file", default=None, help="file 后端的 JSON 路径")
    parser.add_argument("--region", default=None, help="aws 后端区域")
    parser.add_argument("--template", default=".env.example", help="非敏感变量来源")
    parser.add_argument("--env-name", default="dev", help="环境名（写入 MONITORING_ENV）")
    parser.add_argument("--out", default=".env")
    parser.add_argument("--demo", action="store_true", help="同时生成 dev 演示库口令")
    args = parser.parse_args(argv)

    try:
        tpl = parse_env_file(args.template)
        if not tpl:
            raise SecretError(f"模板不存在或为空：{args.template}")
        tpl["MONITORING_ENV"] = args.env_name
        provider = build_provider(args.provider, args.secret_file, args.region)
        values = build_env(tpl, provider, args.demo)
        path = write_env_file(args.out, values)
    except SecretError as exc:
        print(f"❌ 凭据渲染失败：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"❌ 读写失败：{exc}", file=sys.stderr)
        return 2

    print(f"✅ 已生成 {path}（0600，{len(values)} 个变量，后端 {args.provider}）")
    for key in ("GRAFANA_ADMIN_PASSWORD", "PG_MONITOR_PASSWORD", "REDIS_PASSWORD"):
        if key in values:
            print(f"   {key}: {'*' * 8}（{len(values[key])} 位，值不回显）")
    print(f"   PG_MONITOR_DSN: 已拼装（口令已 URL 编码，值不回显）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
