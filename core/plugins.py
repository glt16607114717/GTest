"""
gtest 插件系统 — 扩展框架能力而不修改核心代码

插件类型：
  1. 匹配器插件 — 在 assertor 中注册自定义 JsonPath 匹配器
  2. 工厂插件 — 在适配器中注册自定义数据工厂
  3. 适配器插件 — 注册全新的业务适配器

注册方式：
  - 代码注册：from gtest.plugins import register_matcher; register_matcher("my_match", fn)
  - 配置注册：在 gtest.yaml 的 plugins 段声明
  - 文件发现：放在 gtest/plugins/ 目录下的 .py 文件自动加载
"""

import importlib
import logging
import os
from pathlib import Path
from typing import Callable, Any, Optional

logger = logging.getLogger("gtest.plugins")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 匹配器插件
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_MATCHER_REGISTRY: dict[str, Callable] = {}


def register_matcher(name: str, func: Callable[[Any, Any], tuple[bool, str]]):
    """
    注册自定义匹配器。

    :param name: 匹配器名称（如 "contains_substring"）
    :param func: 函数签名 (actual, expected) → (passed, reason)

    示例：
        def my_matcher(actual, expected):
            return (expected in str(actual), f"期望包含 {expected}")

        register_matcher("contains_substring", my_matcher)
    """
    _MATCHER_REGISTRY[name] = func
    logger.debug(f"匹配器已注册: {name}")


def get_matcher(name: str) -> Callable:
    if name not in _MATCHER_REGISTRY:
        raise KeyError(f"匹配器 '{name}' 未注册。已注册: {list(_MATCHER_REGISTRY.keys())}")
    return _MATCHER_REGISTRY[name]


def list_matchers() -> list[str]:
    return list(_MATCHER_REGISTRY.keys())


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 工厂插件
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_FACTORY_REGISTRY: dict[str, dict[str, Callable]] = {}


def register_factory(adapter_name: str, fixture_name: str, func: Callable):
    """
    注册自定义数据工厂。

    :param adapter_name: 适配器名（如 "rmp"）
    :param fixture_name: 夹具名（如 "robot"）
    :param func: 工厂函数 (adapter) → FixtureRecord

    示例：
        def create_robot(adapter):
            resp = adapter.send_request("/api/admin/robot/add", "POST", {...})
            return FixtureRecord(name="robot", entity_type="robot", entity_id=123)

        register_factory("rmp", "robot", create_robot)
    """
    _FACTORY_REGISTRY.setdefault(adapter_name, {})[fixture_name] = func
    logger.debug(f"工厂已注册: {adapter_name}.{fixture_name}")


def get_factory(adapter_name: str, fixture_name: str) -> Callable:
    adapter_factories = _FACTORY_REGISTRY.get(adapter_name, {})
    if fixture_name not in adapter_factories:
        raise KeyError(
            f"工厂 '{adapter_name}.{fixture_name}' 未注册。"
            f"可用: {list(adapter_factories.keys())}"
        )
    return adapter_factories[fixture_name]


def list_factories(adapter_name: str = None) -> dict:
    if adapter_name:
        return dict(_FACTORY_REGISTRY.get(adapter_name, {}))
    return {k: dict(v) for k, v in _FACTORY_REGISTRY.items()}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 适配器插件
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

_ADAPTER_REGISTRY: dict[str, type] = {}


def register_adapter(name: str, cls: type):
    """注册自定义适配器类"""
    _ADAPTER_REGISTRY[name] = cls
    logger.debug(f"适配器已注册: {name}")


def get_adapter_cls(name: str) -> type:
    if name not in _ADAPTER_REGISTRY:
        raise KeyError(f"适配器 '{name}' 未注册。已注册: {list(_ADAPTER_REGISTRY.keys())}")
    return _ADAPTER_REGISTRY[name]


def list_adapters() -> list[str]:
    return list(_ADAPTER_REGISTRY.keys())


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 插件自动发现
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def load_plugins(plugin_dir: str = None):
    """
    自动加载 plugins/ 目录下的所有 .py 文件。

    每个插件文件应该调用 register_* 系列函数注册自己。
    """
    if plugin_dir is None:
        plugin_dir = Path(__file__).parent.parent / "plugins"

    plugin_path = Path(plugin_dir)
    if not plugin_path.exists():
        return

    for py_file in sorted(plugin_path.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        module_name = f"gtest.plugins.{py_file.stem}"
        try:
            importlib.import_module(module_name)
            logger.debug(f"插件已加载: {py_file.name}")
        except Exception as exc:
            logger.warning(f"插件加载失败 {py_file.name}: {exc}")
