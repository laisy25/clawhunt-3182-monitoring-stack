#!/usr/bin/env python3
"""渲染部署配置：模板 -> prometheus/generated/prometheus.yml、alertmanager/generated/。

变量来源是 .env（由 scripts/render_env.py 从凭据服务 + .env.example 生成）。
渲染后做一次语义校验：抓取间隔、rule_files 通配、alertmanager 目标都不能留占位符，
避免把 __SCRAPE_INTERVAL__ 这种字符串交给 Prometheus 直到运行时才报错。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import yaml

PLACEHOLDER = re.compile(r"__[A-Z0-9_]+__")
DEFAULT_SCRAPE_INTERVAL = "15s"
DEFAULT_ALERTMANAGER_TARGET = "alertmanager:9093"
DEFAULT_RETENTION_DAYS = "30"
DEFAULT_ENV = "dev"


def load_env_file(path: str | Path) -> dict[str, str]:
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


def resolve(values: dict[str, str]) -> dict[str, str]:
    """.env 优先，其次进程环境，最后默认值。"""
    interval = (
        values.get("SCRAPE_INTERVAL")
        or os.environ.get("SCRAPE_INTERVAL")
        or DEFAULT_SCRAPE_INTERVAL
    ).strip()
    if not re.fullmatch(r"[0-9]+(ms|s|m|h)", interval):
        raise ValueError(f"SCRAPE_INTERVAL 格式不合法（{interval}），示例：15s / 1m")
    env_name = (values.get("MONITORING_ENV") or os.environ.get("MONITORING_ENV") or DEFAULT_ENV).strip()
    if not re.fullmatch(r"[a-z0-9_-]+", env_name):
        raise ValueError(f"MONITORING_ENV 只能是小写字母数字与 - _（{env_name}）")
    target = (
        values.get("ALERTMANAGER_TARGET")
        or os.environ.get("ALERTMANAGER_TARGET")
        or DEFAULT_ALERTMANAGER_TARGET
    ).strip()
    webhook = values.get("ALERT_WEBHOOK_URL") or os.environ.get("ALERT_WEBHOOK_URL") or ""
    return {
        "SCRAPE_INTERVAL": interval,
        "MONITORING_ENV": env_name,
        "ALERTMANAGER_TARGET": target,
        "ALERT_WEBHOOK_URL": webhook,
    }


def render(template: str, mapping: dict[str, str]) -> str:
    out = template
    for key, value in mapping.items():
        out = out.replace(f"__{key}__", value)
    leftovers = sorted(set(PLACEHOLDER.findall(out)))
    if leftovers:
        raise ValueError(f"模板存在未替换的占位符：{', '.join(leftovers)}")
    return out


def validate_prometheus(text: str, fields: dict[str, str]) -> dict:
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        raise ValueError("prometheus.yml 解析结果不是 mapping")
    interval = (doc.get("global") or {}).get("scrape_interval")
    if str(interval) != fields["SCRAPE_INTERVAL"]:
        raise ValueError(f"scrape_interval 渲染结果不一致：{interval} != {fields['SCRAPE_INTERVAL']}")
    jobs = [j.get("job_name") for j in doc.get("scrape_configs") or []]
    for required in ("node", "cadvisor", "postgres", "redis"):
        if required not in jobs:
            raise ValueError(f"缺少必需的抓取 job：{required}")
    if not doc.get("rule_files"):
        raise ValueError("缺少 rule_files")
    targets = (doc.get("alerting") or {}).get("alertmanagers") or []
    if not targets or fields["ALERTMANAGER_TARGET"] not in targets[0]["static_configs"][0]["targets"]:
        raise ValueError("alertmanager 目标未渲染")
    return doc


def validate_alertmanager(text: str, fields: dict[str, str]) -> dict:
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        raise ValueError("alertmanager.yml 解析结果不是 mapping")
    receivers = doc.get("receivers") or []
    urls = [w.get("url") for r in receivers for w in (r.get("webhook_configs") or [])]
    if not urls or urls[0] != fields["ALERT_WEBHOOK_URL"]:
        raise ValueError("alertmanager webhook 未渲染为 .env 里的地址")
    return doc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="渲染 Prometheus / Alertmanager 配置")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--out-dir", default=".")
    args = parser.parse_args(argv)

    root = Path(args.out_dir)
    values = load_env_file(Path(args.env_file))
    try:
        fields = resolve(values)
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    if not fields["ALERT_WEBHOOK_URL"]:
        print("❌ 缺少 ALERT_WEBHOOK_URL（应由凭据服务提供）", file=sys.stderr)
        return 2

    prom_tpl = (root / "prometheus" / "prometheus.yml.tmpl").read_text(encoding="utf-8")
    prom_text = render(prom_tpl, fields)
    validate_prometheus(prom_text, fields)
    prom_out = root / "prometheus" / "generated" / "prometheus.yml"
    prom_out.parent.mkdir(parents=True, exist_ok=True)
    prom_out.write_text(prom_text, encoding="utf-8")

    am_tpl = (root / "alertmanager" / "alertmanager.yml.tmpl").read_text(encoding="utf-8")
    am_text = render(am_tpl, fields)
    validate_alertmanager(am_text, fields)
    am_out = root / "alertmanager" / "generated" / "alertmanager.yml"
    am_out.parent.mkdir(parents=True, exist_ok=True)
    am_out.write_text(am_text, encoding="utf-8")

    print(f"✅ 已渲染 {prom_out}（scrape_interval={fields['SCRAPE_INTERVAL']}，"
          f"env={fields['MONITORING_ENV']}）")
    print(f"✅ 已渲染 {am_out}（webhook 已注入，值不回显）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
