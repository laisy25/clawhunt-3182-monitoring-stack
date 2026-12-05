#!/usr/bin/env python3
"""按节点清单生成 Prometheus file_sd 目标文件。

用法：
    python scripts/gen_targets.py --inventory inventory/nodes.dev.yml \
        --out prometheus/targets [--env dev] [--check]

输出（每次覆盖，内容按地址排序，幂等）：
    targets/node.json      每个节点一条，标签 env / node / role
    targets/cadvisor.json  每个节点一条，标签 env / node / role
    targets/postgres.json  每个库一条，标签 env / node / db
    targets/redis.json     每个库一条，标签 env / node / db

设计约束：
  * 清单里节点名必须唯一，库名也必须唯一，重名直接报错（否则面板变量会串）；
  * 节点缺少 node_exporter / cadvisor 地址时报错，而不是静默跳过——
    静默跳过会让某个应用节点在面板里永远缺一条线，很难发现；
  * 生成结果只依赖输入文件，重复执行字节级一致，方便 diff 与回滚。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

JOB_FILES = ("node.json", "cadvisor.json", "postgres.json", "redis.json")
NODE_AGENT_KEYS = ("node_exporter", "cadvisor")


class InventoryError(ValueError):
    """节点清单不合法。"""


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise InventoryError(message)


def load_inventory(path: str | Path) -> dict[str, Any]:
    raw = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    _require(isinstance(data, dict), f"{path}: 清单根节点必须是 mapping")
    return data


def _address(value: Any, where: str) -> str:
    _require(isinstance(value, str) and value.strip() != "", f"{where}: 地址必须是非空字符串")
    addr = value.strip()
    _require("://" not in addr, f"{where}: 地址只写 host:port，不要带协议前缀（{addr}）")
    host, _, port = addr.rpartition(":")
    _require(host != "" and port.isdigit(), f"{where}: 地址必须是 host:port（{addr}）")
    _require(0 < int(port) < 65536, f"{where}: 端口越界（{addr}）")
    return addr


def build_targets(inventory: dict[str, Any], env: str | None = None) -> dict[str, list[dict]]:
    env_name = str(env or inventory.get("env") or "").strip()
    _require(env_name != "", "清单缺少 env 字段")

    nodes = inventory.get("nodes")
    _require(isinstance(nodes, list) and nodes, "清单缺少 nodes 列表")
    databases = inventory.get("databases") or []
    _require(isinstance(databases, list), "databases 必须是列表")

    node_targets: list[dict] = []
    cadvisor_targets: list[dict] = []
    seen_nodes: set[str] = set()
    node_index: dict[str, str] = {}

    for i, node in enumerate(nodes):
        where = f"nodes[{i}]"
        _require(isinstance(node, dict), f"{where}: 必须是 mapping")
        name = str(node.get("name") or "").strip()
        _require(name != "", f"{where}: 缺少 name")
        _require(name not in seen_nodes, f"{where}: 节点名重复（{name}）")
        seen_nodes.add(name)
        node_index[name] = name
        role = str(node.get("role") or "app").strip()
        _require(role in ("app", "monitoring"), f"{where}.role: 只能是 app / monitoring（{role}）")

        for key in NODE_AGENT_KEYS:
            if key not in node:
                raise InventoryError(f"{where}.{key}: 节点 {name} 缺少 {key} 抓取地址")
            addr = _address(node[key], f"{where}.{key}")
            entry = {
                "targets": [addr],
                "labels": {"env": env_name, "node": name, "role": role},
            }
            (node_targets if key == "node_exporter" else cadvisor_targets).append(entry)

    pg_targets: list[dict] = []
    redis_targets: list[dict] = []
    seen_dbs: set[str] = set()
    for i, db in enumerate(databases):
        where = f"databases[{i}]"
        _require(isinstance(db, dict), f"{where}: 必须是 mapping")
        name = str(db.get("name") or "").strip()
        _require(name != "", f"{where}: 缺少 name")
        _require(name not in seen_dbs, f"{where}: 库名重复（{name}）")
        seen_dbs.add(name)
        db_type = str(db.get("type") or "").strip()
        _require(db_type in ("postgres", "redis"), f"{where}.type: 只能是 postgres / redis（{db_type}）")
        owner = str(db.get("node") or "").strip()
        _require(owner in node_index, f"{where}.node: 未在 nodes 里登记的节点（{owner}）")
        addr = _address(db.get("exporter"), f"{where}.exporter")
        entry = {
            "targets": [addr],
            "labels": {"env": env_name, "node": owner, "db": name},
        }
        (pg_targets if db_type == "postgres" else redis_targets).append(entry)

    def sort_key(item: dict) -> tuple:
        labels = item["labels"]
        return (item["targets"][0], labels.get("node", ""), labels.get("db", ""))

    return {
        "node.json": sorted(node_targets, key=sort_key),
        "cadvisor.json": sorted(cadvisor_targets, key=sort_key),
        "postgres.json": sorted(pg_targets, key=sort_key),
        "redis.json": sorted(redis_targets, key=sort_key),
    }


def write_targets(files: dict[str, list[dict]], out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in JOB_FILES:
        payload = json.dumps(files[name], ensure_ascii=False, indent=2) + "\n"
        path = out / name
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(path)
        written.append(path)
    return written


def summarize(files: dict[str, list[dict]]) -> str:
    parts = [f"{name}={len(rows)}" for name, rows in files.items()]
    total = sum(len(rows) for rows in files.values())
    return "生成抓取目标：" + "，".join(parts) + f"，合计 {total} 条"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按节点清单生成 Prometheus file_sd 目标文件")
    parser.add_argument("--inventory", required=True, help="节点清单 YAML")
    parser.add_argument("--out", default="prometheus/targets", help="目标文件输出目录")
    parser.add_argument("--env", default=None, help="覆盖清单里的 env 标签")
    parser.add_argument("--check", action="store_true", help="只校验清单，不写文件")
    args = parser.parse_args(argv)

    try:
        inventory = load_inventory(args.inventory)
        files = build_targets(inventory, args.env)
    except (InventoryError, OSError, yaml.YAMLError) as exc:
        print(f"❌ 节点清单不合法：{exc}", file=sys.stderr)
        return 2

    if args.check:
        print("✅ 节点清单合法：" + summarize(files))
        return 0

    written = write_targets(files, args.out)
    print(summarize(files))
    for path in written:
        print(f"  - {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
