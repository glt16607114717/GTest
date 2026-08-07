"""
gtest 变量上下文 — 实现用例之间的状态传递

机制：
  1. 用例 A 声明 extract，从响应中提取值存入上下文
  2. 用例 B 的 params/url 中使用 ${var} 引用该值

示例：
  用例 A（创建客户）:
    "extract": {"customer_id": "$.data.id"}   ← 从响应提取 id 存为 customer_id

  用例 B（查询客户）:
    "url": "/api/customer/${customer_id}"     ← 引用变量
"""

import re
import json
from typing import Any

from jsonpath_ng.ext import parse as jp_parse


_VAR_PATTERN = re.compile(r"\$\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class Context:
    """跨用例共享的变量上下文"""

    def __init__(self):
        self._vars: dict[str, Any] = {}

    def set(self, name: str, value: Any):
        self._vars[name] = value

    def get(self, name: str, default=None) -> Any:
        return self._vars.get(name, default)

    def all(self) -> dict:
        return dict(self._vars)

    def clear(self):
        self._vars.clear()

    # ──────────────────────────────────────────────
    # 变量提取：从 HTTP 响应中提取值
    # ──────────────────────────────────────────────

    def extract(self, response_body: Any, rules: dict[str, str]):
        """
        从响应 body 中按 JsonPath 提取值，存入上下文。

        :param response_body: 已解析的 JSON dict/list
        :param rules: {"变量名": "$.data.id"}
        """
        for var_name, jp_expr in rules.items():
            try:
                matches = jp_parse(jp_expr).find(response_body)
                if matches:
                    self._vars[var_name] = matches[0].value
                else:
                    self._vars[var_name] = None
            except Exception as exc:
                raise ExtractError(
                    f"提取变量 '{var_name}' 失败: JsonPath '{jp_expr}' 错误: {exc}"
                )

    # ──────────────────────────────────────────────
    # 变量替换：把 ${var} 替换为上下文中的实际值
    # ──────────────────────────────────────────────

    def resolve(self, obj: Any) -> Any:
        """
        递归遍历 dict/list/str，把所有 ${var} 替换为实际值。

        支持：
          "http://.../${id}"    → 字符串插值
          "${id}"               → 纯变量（返回原始类型，可能是 int）
          {"key": "${val}"}     → dict 值替换
          ["${a}", "${b}"]      → list 元素替换
        """
        if isinstance(obj, str):
            return self._resolve_str(obj)
        if isinstance(obj, dict):
            return {k: self.resolve(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.resolve(v) for v in obj]
        return obj

    def _resolve_str(self, s: str) -> Any:
        """单个字符串的变量替换"""
        matches = list(_VAR_PATTERN.finditer(s))

        if not matches:
            return s

        # 整个字符串就是一个纯变量引用 → 返回原始类型（int/list/...）
        if len(matches) == 1 and matches[0].group(0) == s:
            var_name = matches[0].group(1)
            if var_name not in self._vars:
                raise ResolveError(f"变量 '{var_name}' 未定义")
            return self._vars[var_name]

        # 字符串插值（多个变量或混合文本）→ 拼接为字符串
        def _repl(m):
            var_name = m.group(1)
            if var_name not in self._vars:
                raise ResolveError(f"变量 '{var_name}' 未定义")
            return str(self._vars[var_name])

        return _VAR_PATTERN.sub(_repl, s)

    def __repr__(self):
        return f"<Context vars={list(self._vars.keys())}>"


class ContextError(Exception):
    pass


class ExtractError(ContextError):
    pass


class ResolveError(ContextError):
    pass
