"""共享 fixture：仓库根目录、YAML/JSON 读取、脚本模块导入。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def gen_targets():
    return load_module("gen_targets_under_test", "gen_targets.py")


@pytest.fixture(scope="session")
def render_config():
    return load_module("render_config_under_test", "render_config.py")


@pytest.fixture(scope="session")
def render_env():
    return load_module("render_env_under_test", "render_env.py")


@pytest.fixture(scope="session")
def yaml_doc():
    def _load(path: str | Path):
        return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))

    return _load


@pytest.fixture(scope="session")
def json_doc():
    def _load(path: str | Path):
        return json.loads((ROOT / path).read_text(encoding="utf-8"))

    return _load
