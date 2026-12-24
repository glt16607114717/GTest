"""
gtest 环境变量加载器 — 从项目根 .env 文件注入环境变量

密码等敏感凭据一律不入代码、不入库：
  - 真实值放本地 .env（.gitignore 已忽略）
  - 模板见 .env.example
  - 系统环境变量优先级高于 .env（只填不覆盖）

设计约束：
  - 不引入 python-dotenv 依赖（解析逻辑 < 60 行，零依赖更稳）
  - load_env() 幂等，谁用谁调（rmp/aios/db_assertor/config 各自调用）
"""

import os
from pathlib import Path

ROOT = Path(__file__).parent.parent

_loaded = False


def load_env() -> None:
    """把项目根 .env 注入 os.environ（幂等，重复调用只跑一次）"""
    global _loaded
    if _loaded:
        return
    _loaded = True

    env_path = ROOT / ".env"
    if not env_path.exists():
        return

    try:
        raw = env_path.read_text(encoding="utf-8")
    except OSError as exc:
        # 不静默报错：.env 存在但读失败必须暴露
        print(f"[gtest.env] 读取 .env 失败: {exc}")
        return

    for line_no, line in enumerate(raw.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            print(f"[gtest.env] .env 第 {line_no} 行缺 '='，已跳过: {line[:50]}")
            continue

        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        # 去掉成对的单/双引号包裹
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]

        if not key:
            print(f"[gtest.env] .env 第 {line_no} 行键为空，已跳过")
            continue
        if key not in os.environ:
            os.environ[key] = value


def env_or_none(*keys: str) -> str | None:
    """按顺序取第一个非空环境变量，全空返回 None。

    env_or_none("GTEST_RMP_PASSWORD_GRAY", "GTEST_RMP_PASSWORD")
    """
    for key in keys:
        val = os.environ.get(key)
        if val:
            return val
    return None
