"""节点清单 -> file_sd 目标文件：格式、标签、幂等、错误处理。"""

from __future__ import annotations

import json

import yaml

INVENTORY_DEV = {
    "env": "dev",
    "nodes": [
        {"name": "node-a", "role": "app", "node_exporter": "10.0.0.5:9100", "cadvisor": "10.0.0.5:8080"},
        {"name": "node-b", "role": "monitoring", "node_exporter": "10.0.0.6:9100", "cadvisor": "10.0.0.6:8080"},
    ],
    "databases": [
        {"name": "pg-main", "type": "postgres", "exporter": "10.0.0.9:9187", "node": "node-a"},
        {"name": "redis-main", "type": "redis", "exporter": "10.0.0.9:9121", "node": "node-a"},
    ],
}


def test_generates_four_job_files(gen_targets):
    files = gen_targets.build_targets(INVENTORY_DEV)
    assert set(files) == {"node.json", "cadvisor.json", "postgres.json", "redis.json"}
    assert len(files["node.json"]) == 2
    assert len(files["cadvisor.json"]) == 2
    assert len(files["postgres.json"]) == 1
    assert len(files["redis.json"]) == 1


def test_node_labels_carry_env_node_role(gen_targets):
    files = gen_targets.build_targets(INVENTORY_DEV)
    node = files["node.json"][0]
    assert node["targets"] == ["10.0.0.5:9100"]
    assert node["labels"] == {"env": "dev", "node": "node-a", "role": "app"}


def test_database_labels_carry_db_and_owner_node(gen_targets):
    files = gen_targets.build_targets(INVENTORY_DEV)
    pg = files["postgres.json"][0]
    assert pg["labels"]["db"] == "pg-main"
    assert pg["labels"]["node"] == "node-a"
    assert pg["labels"]["env"] == "dev"


def test_env_override(gen_targets):
    files = gen_targets.build_targets(INVENTORY_DEV, env="staging")
    assert all(row["labels"]["env"] == "staging" for rows in files.values() for row in rows)


def test_output_is_sorted_and_idempotent(gen_targets, tmp_path):
    files = gen_targets.build_targets(INVENTORY_DEV)
    first = gen_targets.write_targets(files, tmp_path)
    snapshot = {p.name: p.read_text(encoding="utf-8") for p in first}
    second = gen_targets.write_targets(gen_targets.build_targets(INVENTORY_DEV), tmp_path)
    assert snapshot == {p.name: p.read_text(encoding="utf-8") for p in second}
    payload = json.loads(snapshot["node.json"])
    assert [row["labels"]["node"] for row in payload] == ["node-a", "node-b"]


def test_rejects_duplicate_node_names(gen_targets):
    broken = {
        "env": "dev",
        "nodes": [
            {"name": "dup", "node_exporter": "a:9100", "cadvisor": "a:8080"},
            {"name": "dup", "node_exporter": "b:9100", "cadvisor": "b:8080"},
        ],
    }
    try:
        gen_targets.build_targets(broken)
    except gen_targets.InventoryError as exc:
        assert "重复" in str(exc)
    else:
        raise AssertionError("重名节点应该报错")


def test_rejects_missing_exporter_address(gen_targets):
    broken = {
        "env": "dev",
        "nodes": [{"name": "node-a", "node_exporter": "10.0.0.5:9100"}],
    }
    try:
        gen_targets.build_targets(broken)
    except gen_targets.InventoryError as exc:
        assert "cadvisor" in str(exc)
    else:
        raise AssertionError("缺 cadvisor 地址应该报错")


def test_rejects_address_with_scheme(gen_targets):
    broken = {
        "env": "dev",
        "nodes": [{"name": "n", "node_exporter": "http://10.0.0.5:9100", "cadvisor": "10.0.0.5:8080"}],
    }
    try:
        gen_targets.build_targets(broken)
    except gen_targets.InventoryError as exc:
        assert "协议" in str(exc)
    else:
        raise AssertionError("带协议前缀应报错")


def test_rejects_database_on_unknown_node(gen_targets):
    broken = dict(INVENTORY_DEV)
    broken["databases"] = [{"name": "pg", "type": "postgres", "exporter": "x:9187", "node": "not-registered"}]
    try:
        gen_targets.build_targets(broken)
    except gen_targets.InventoryError as exc:
        assert "未在 nodes" in str(exc)
    else:
        raise AssertionError("未登记节点应报错")


def test_cli_writes_files_and_reports_summary(gen_targets, tmp_path, capsys):
    inv = tmp_path / "nodes.dev.yml"
    inv.write_text(yaml.safe_dump(INVENTORY_DEV, allow_unicode=True), encoding="utf-8")
    out = tmp_path / "targets"
    code = gen_targets.main(["--inventory", str(inv), "--out", str(out)])
    assert code == 0
    assert (out / "node.json").exists()
    printed = capsys.readouterr().out
    assert "合计" in printed and "node.json=2" in printed


def test_cli_check_mode_does_not_write(gen_targets, tmp_path):
    inv = tmp_path / "nodes.dev.yml"
    inv.write_text(yaml.safe_dump(INVENTORY_DEV, allow_unicode=True), encoding="utf-8")
    out = tmp_path / "targets"
    assert gen_targets.main(["--inventory", str(inv), "--out", str(out), "--check"]) == 0
    assert not out.exists()


def test_cli_bad_inventory_exit_code(gen_targets, tmp_path):
    inv = tmp_path / "bad.yml"
    inv.write_text("env: dev\nnodes: []\n", encoding="utf-8")
    assert gen_targets.main(["--inventory", str(inv), "--out", str(tmp_path / "t")]) == 2


def test_shipped_dev_inventory_is_valid(gen_targets, root):
    inventory = yaml.safe_load((root / "inventory" / "nodes.dev.yml").read_text(encoding="utf-8"))
    files = gen_targets.build_targets(inventory)
    assert files["node.json"], "dev 清单至少要有一个节点"
    assert files["postgres.json"] and files["redis.json"]


def test_example_prod_inventory_is_valid_and_private(gen_targets, root):
    inventory = yaml.safe_load((root / "inventory" / "nodes.example.yml").read_text(encoding="utf-8"))
    files = gen_targets.build_targets(inventory)
    assert len(files["node.json"]) == 4
    for row in files["node.json"]:
        host = row["targets"][0].rsplit(":", 1)[0]
        assert host.startswith("10."), f"生产样例必须是私网地址：{host}"
