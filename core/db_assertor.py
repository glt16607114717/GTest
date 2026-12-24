"""
gtest 数据库断言引擎 — 直接查 MySQL 验证接口的副作用

解决核心痛点："接口返回 200 不代表数据写对了"

用例写法：
  "db_assert": [
    {
      "name": "客户已创建",
      "query": "SELECT id, name, is_delete FROM r_customer WHERE id = ${customer_id}",
      "assert": {
        "rowcount": {"gte": 1},
        "fields": {
          "name": {"eq": "${customer_name}"},
          "is_delete": {"eq": 0}
        }
      }
    }
  ]
"""

import re
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import mysql.connector

from core.config import config

logger = logging.getLogger("gtest.db_assertor")


@dataclass
class DbAssertionResult:
    """单条数据库断言的结果"""
    name: str                                    # 断言名称
    passed: bool
    query: str = ""
    rowcount: int = 0
    actual_row: dict = field(default_factory=dict, repr=False)  # 实际查到的行
    assertions: list = field(default_factory=list)               # 逐字段断言结果
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "passed": self.passed,
            "query": self.query,
            "rowcount": self.rowcount,
            "actual_row": self.actual_row,
            "assertions": self.assertions,
            "error": self.error,
        }


# ──────────────────────────────────────────────
# 连接池管理
# ──────────────────────────────────────────────

_CONNECTIONS: dict[str, mysql.connector.MySQLConnection] = {}


def _missing_db(field: str, env_key: str) -> str:
    """数据库必填项缺失时立即报错（不做静默兜底）"""
    raise RuntimeError(
        f"数据库 {field} 未配置：请在 .env 或系统环境变量中设置 {env_key}"
        f"（模板见 .env.example），或在 gtest.yaml database 段配置"
    )


def get_connection(db_config_key: str = "default") -> mysql.connector.MySQLConnection:
    """
    获取数据库连接。

    连接配置从 gtest.yaml 的 database 段读取，
    或从环境变量 GTEST_DB_HOST/USER/PASSWORD 等读取。
    """
    if db_config_key in _CONNECTIONS:
        conn = _CONNECTIONS[db_config_key]
        try:
            conn.ping(reconnect=True, attempts=2, delay=1)
            return conn
        except Exception:
            del _CONNECTIONS[db_config_key]

    # 连接参数：环境变量 > gtest.yaml database 段 > 报错
    # 凭据一律不入代码（.env 模板见 .env.example）
    import os
    from core.env import load_env
    load_env()
    db_params = {
        "host": os.environ.get("GTEST_DB_HOST") or config.get("database", "host") or _missing_db("host", "GTEST_DB_HOST"),
        "port": int(os.environ.get("GTEST_DB_PORT") or config.get("database", "port") or 3306),
        "user": os.environ.get("GTEST_DB_USER") or config.get("database", "user") or _missing_db("user", "GTEST_DB_USER"),
        "password": os.environ.get("GTEST_DB_PASSWORD") or config.get("database", "password") or _missing_db("password", "GTEST_DB_PASSWORD"),
        "database": os.environ.get("GTEST_DB_NAME") or config.get("database", "name") or _missing_db("database", "GTEST_DB_NAME"),
        "charset": "utf8mb4",
        "connect_timeout": config.get("database", "timeout", default=10),
    }

    logger.debug(f"DB 连接: {db_params['user']}@{db_params['host']}:{db_params['port']}/{db_params['database']}")
    conn = mysql.connector.connect(**db_params)
    _CONNECTIONS[db_config_key] = conn
    return conn


def close_all_connections():
    """关闭所有数据库连接（套件结束时调用）"""
    for key, conn in list(_CONNECTIONS.items()):
        try:
            conn.close()
        except Exception:
            pass
    _CONNECTIONS.clear()


# ──────────────────────────────────────────────
# 数据库断言执行器
# ──────────────────────────────────────────────

class DbAssertor:
    """
    数据库断言执行器。

    执行 SQL 查询 → 取第一行结果 → 逐字段断言。
    """

    def __init__(self, context=None):
        """
        :param context: Context 实例（用于 ${var} 替换 SQL 中的变量）
        """
        self._context = context

    def evaluate(self, db_asserts: list[dict]) -> list[DbAssertionResult]:
        """
        执行多条数据库断言。

        :param db_asserts: 断言规则列表
        :return: 断言结果列表
        """
        results: list[DbAssertionResult] = []

        for rule in db_asserts:
            result = self._evaluate_one(rule)
            results.append(result)

        return results

    def _evaluate_one(self, rule: dict) -> DbAssertionResult:
        """执行单条数据库断言"""
        name = rule.get("name", "未命名断言")
        query = rule.get("query", "")
        assert_rules = rule.get("assert", {})

        result = DbAssertionResult(name=name, passed=False, query=query)

        try:
            # 变量替换
            if self._context:
                query = self._context.resolve(query)
                result.query = query

            # 执行查询
            conn = get_connection()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(query)
            rows = cursor.fetchall()
            cursor.close()

            result.rowcount = len(rows)

            if not rows:
                # 行数断言
                rowcount_rule = assert_rules.get("rowcount", {})
                if rowcount_rule:
                    passed, reason = self._check_rowcount(0, rowcount_rule)
                    result.passed = passed
                    result.assertions = [{
                        "rule": f"rowcount {rowcount_rule}",
                        "passed": passed,
                        "actual": 0,
                        "reason": reason,
                    }]
                else:
                    result.passed = False
                    result.error = "查询无结果且未定义 rowcount 断言"
                return result

            # 取第一行做字段断言
            actual_row = rows[0]
            result.actual_row = {k: v for k, v in actual_row.items()}

            # 行数断言
            all_passed = True
            field_assertions = []

            rowcount_rule = assert_rules.get("rowcount")
            if rowcount_rule:
                passed, reason = self._check_rowcount(len(rows), rowcount_rule)
                field_assertions.append({
                    "rule": f"rowcount {rowcount_rule}",
                    "passed": passed,
                    "actual": len(rows),
                    "reason": reason,
                })
                all_passed = all_passed and passed

            # 字段断言
            fields_rule = assert_rules.get("fields", {})
            for field_name, field_rule in fields_rule.items():
                actual_val = actual_row.get(field_name)

                # 值可能也是变量引用（如 ${customer_name}）
                if self._context and isinstance(actual_val, str):
                    pass  # actual 不需要替换

                # 期望值需要替换变量
                for matcher, expected in field_rule.items():
                    if self._context:
                        try:
                            expected = self._context.resolve(expected)
                        except Exception:
                            pass

                    passed, reason = self._check_field(actual_val, matcher, expected)
                    field_assertions.append({
                        "rule": f"{field_name} {matcher} {_short_repr(expected)}",
                        "passed": passed,
                        "actual": _short_repr(actual_val),
                        "expected": _short_repr(expected),
                        "reason": reason,
                    })
                    all_passed = all_passed and passed

            result.assertions = field_assertions
            result.passed = all_passed

        except Exception as exc:
            result.passed = False
            result.error = f"数据库断言执行异常: {exc}"
            logger.exception(f"DB 断言 '{name}' 执行异常")

        return result

    def _check_rowcount(self, actual: int, rule: dict) -> tuple[bool, str]:
        """检查行数"""
        for matcher, expected in rule.items():
            expected = int(expected)
            if matcher == "eq" and actual != expected:
                return (False, f"期望行数 {expected}, 实际 {actual}")
            if matcher == "gte" and actual < expected:
                return (False, f"期望行数 >= {expected}, 实际 {actual}")
            if matcher == "lte" and actual > expected:
                return (False, f"期望行数 <= {expected}, 实际 {actual}")
            if matcher == "gt" and actual <= expected:
                return (False, f"期望行数 > {expected}, 实际 {actual}")
            if matcher == "lt" and actual >= expected:
                return (False, f"期望行数 < {expected}, 实际 {actual}")
        return (True, "")

    def _check_field(self, actual: Any, matcher: str, expected: Any) -> tuple[bool, str]:
        """检查字段值（复用 assertor 的匹配器逻辑）"""
        # 延迟导入避免循环
        from core.assertor import _do_match
        return _do_match(matcher, actual, expected)


def _short_repr(val: Any) -> str:
    """简短 repr，避免 None/datetime 等显示过长"""
    if val is None:
        return "NULL"
    s = str(val)
    if len(s) > 80:
        return s[:80] + "..."
    return s
