"""
gtest 配置加载器 — 从 gtest.yaml 加载全局配置

配置优先级（从高到低）：
  1. CLI 参数
  2. 套件文件中的 adapter_config
  3. gtest.yaml
  4. 代码默认值
"""

import os
import yaml
from pathlib import Path
from typing import Any, Optional

# 项目根目录（gtest.py 所在目录）
ROOT = Path(__file__).parent.parent


class Config:
    """全局配置单例"""

    _instance: Optional["Config"] = None
    _data: dict = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._data = cls._load()
        return cls._instance

    @staticmethod
    def _load() -> dict:
        """从 gtest.yaml 加载配置"""
        config_path = ROOT / "gtest.yaml"
        if not config_path.exists():
            return {}

        with open(config_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        # 环境变量覆盖（GTEST_* 前缀）
        _apply_env_overrides(data)
        return data

    def get(self, *keys, default=None):
        """
        按路径获取配置值。

        Config().get("adapters", "rmp", "default_account")
        → "ca-admin"
        """
        val = self._data
        for key in keys:
            if isinstance(val, dict) and key in val:
                val = val[key]
            else:
                return default
        return val

    def get_section(self, *keys) -> dict:
        """获取整个配置段（字典）"""
        result = self.get(*keys, default={})
        return result if isinstance(result, dict) else {}

    def reload(self):
        """热重载配置（开发期用）"""
        self._data = self._load()


def _apply_env_overrides(data: dict):
    """从环境变量 GTEST_* 覆盖配置（点号分隔路径）"""
    for env_key, env_val in os.environ.items():
        if not env_key.startswith("GTEST_"):
            continue
        path = env_key[6:].lower().split("_")
        _set_nested(data, path, env_val)


def _set_nested(d: dict, path: list, value: Any):
    """设置嵌套字典的值"""
    for key in path[:-1]:
        d = d.setdefault(key, {})
    d[path[-1]] = value


# 便捷访问
config = Config()
