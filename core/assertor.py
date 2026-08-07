"""
gtest 断言引擎 — 把自然语言 expect 变成机器可判定的结构化断言

支持两种断言形式：
  1. "status": 200                          — HTTP 状态码断言
  2. "jsonpath": { "$.code": {"eq": 200} }   — JsonPath 提取 + 匹配器断言

匹配器清单：
  eq/ne          等于/不等于
  gt/gte/lt/lte  大小比较（数值）
  contains       包含（字符串/列表）
  not_contains   不包含
  regex          正则匹配
  exists         字段存在
  not_exists     字段不存在
  in/not_in      在/不在集合中
  length_eq/gt/lt/lte 长度比较
  not_empty/is_empty 非空/为空
  type           类型检查（str/int/float/bool/list/dict/None）
  sorted_asc     列表升序排列（dict 列表需指定字段名）
  sorted_desc    列表降序排列（dict 列表需指定字段名）
  unique         列表元素唯一
"""

import re
import json
from dataclasses import dataclass, field
from typing import Any, Optional

from jsonpath_ng.ext import parse as jp_parse


class _Missing:
    """JsonPath 未匹配到任何值的哨兵"""
    def __repr__(self):
        return "<MISSING>"
    def __bool__(self):
        return False

_MISSING = _Missing()

_TYPE_MAP = {
    "str": str, "int": int, "float": (int, float),
    "bool": bool, "list": list, "dict": dict, "None": type(None),
}


@dataclass
class AssertionResult:
    """单条断言的判定结果"""
    rule: str                        # 人类可读的规则描述 "$.code eq 200"
    passed: bool                     # 是否通过
    actual: Any = None               # 实际值（MISSING 时为 <MISSING>）
    expected: Any = None             # 期望值
    reason: str = ""                 # 失败原因

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "passed": self.passed,
            "actual": repr(self.actual),
            "expected": repr(self.expected),
            "reason": self.reason,
        }


# ──────────────────────────────────────────────
# 匹配器
# ──────────────────────────────────────────────

def _safe_len(val: Any) -> Optional[int]:
    try:
        return len(val)
    except TypeError:
        return None


def _do_match(matcher: str, actual: Any, expected: Any) -> tuple[bool, str]:
    """执行单个匹配器，返回 (是否通过, 失败原因)"""

    if matcher == "eq":
        return (actual == expected, f"期望 {expected!r}, 实际 {actual!r}")
    if matcher == "ne":
        return (actual != expected, f"期望不等于 {expected!r}, 实际 {actual!r}")
    if matcher == "gt":
        ok = isinstance(actual, (int, float)) and actual > expected
        return (ok, f"期望 > {expected}, 实际 {actual!r}")
    if matcher == "gte":
        ok = isinstance(actual, (int, float)) and actual >= expected
        return (ok, f"期望 >= {expected}, 实际 {actual!r}")
    if matcher == "lt":
        ok = isinstance(actual, (int, float)) and actual < expected
        return (ok, f"期望 < {expected}, 实际 {actual!r}")
    if matcher == "lte":
        ok = isinstance(actual, (int, float)) and actual <= expected
        return (ok, f"期望 <= {expected}, 实际 {actual!r}")
    if matcher == "contains":
        ok = hasattr(actual, "__contains__") and expected in actual
        return (ok, f"期望包含 {expected!r}, 实际 {actual!r}")
    if matcher == "not_contains":
        ok = not hasattr(actual, "__contains__") or expected not in actual
        return (ok, f"期望不包含 {expected!r}, 实际 {actual!r}")
    if matcher == "regex":
        ok = isinstance(actual, str) and re.search(expected, actual) is not None
        return (ok, f"期望匹配正则 /{expected}/, 实际 {actual!r}")
    if matcher == "exists":
        return (actual is not _MISSING, "字段不存在")
    if matcher == "not_exists":
        return (actual is _MISSING, "字段存在但期望不存在")
    if matcher == "in":
        ok = isinstance(expected, (list, tuple, set)) and actual in expected
        return (ok, f"期望在 {expected!r} 中, 实际 {actual!r}")
    if matcher == "not_in":
        ok = isinstance(expected, (list, tuple, set)) and actual not in expected
        return (ok, f"期望不在 {expected!r} 中, 实际 {actual!r}")
    if matcher == "length_eq":
        n = _safe_len(actual)
        ok = n is not None and n == expected
        return (ok, f"期望长度 == {expected}, 实际长度 {n}")
    if matcher == "length_gt":
        n = _safe_len(actual)
        ok = n is not None and n > expected
        return (ok, f"期望长度 > {expected}, 实际长度 {n}")
    if matcher == "length_lt":
        n = _safe_len(actual)
        ok = n is not None and n < expected
        return (ok, f"期望长度 < {expected}, 实际长度 {n}")
    if matcher == "length_lte":
        n = _safe_len(actual)
        ok = n is not None and n <= expected
        return (ok, f"期望长度 <= {expected}, 实际长度 {n}")
    if matcher == "not_empty":
        return (bool(actual), f"期望非空, 实际 {actual!r}")
    if matcher == "is_empty":
        return (not bool(actual), f"期望为空, 实际 {actual!r}")
    if matcher == "type":
        tp = _TYPE_MAP.get(expected)
        ok = tp is not None and isinstance(actual, tp)
        return (ok, f"期望类型 {expected}, 实际类型 {type(actual).__name__}")
    if matcher == "sorted_asc":
        # 验证列表是否升序排列（expected 为字段名或 None）
        ok, detail = _check_sorted(actual, expected, ascending=True)
        return (ok, detail)
    if matcher == "sorted_desc":
        ok, detail = _check_sorted(actual, expected, ascending=False)
        return (ok, detail)
    if matcher == "unique":
        # 验证列表元素是否唯一
        if not isinstance(actual, list):
            return (False, f"期望 list 类型做唯一性检查, 实际 {type(actual).__name__}")
        seen = []
        dupes = []
        for item in actual:
            if item in seen:
                dupes.append(item)
            seen.append(item)
        ok = len(dupes) == 0
        return (ok, f"期望元素唯一, 重复值: {dupes}" if not ok else "元素唯一")

    return (False, f"未知匹配器: {matcher}")


def _check_sorted(val: Any, field_name: Any, ascending: bool = True) -> tuple[bool, str]:
    """检查列表是否有序排列。

    :param val: 要检查的值（list 或 list[dict]）
    :param field_name: 如果列表元素是 dict，指定按哪个字段排序；None 则直接比较元素
    :param ascending: True=升序, False=降序
    """
    if not isinstance(val, list):
        return (False, f"期望 list 类型做排序检查, 实际 {type(val).__name__}")
    if len(val) <= 1:
        return (True, "列表长度<=1, 视为有序")

    # 提取比较序列
    if field_name and isinstance(val[0], dict):
        seq = [item.get(field_name) for item in val]
        field_desc = f"按字段 '{field_name}' "
    else:
        seq = list(val)
        field_desc = ""

    # 处理 None 值（数据库 NULL 排在最后）
    has_none = any(v is None for v in seq)
    non_none = [v for v in seq if v is not None]

    try:
        if ascending:
            sorted_seq = sorted(non_none, reverse=False)
        else:
            sorted_seq = sorted(non_none, reverse=True)
    except TypeError:
        return (False, f"{field_desc}元素类型混合, 无法排序")

    if non_none != sorted_seq:
        direction = "升序" if ascending else "降序"
        return (False, f"期望{field_desc}{direction}, 实际顺序不符. 前3个值: {seq[:3]}")

    if has_none:
        return (True, f"{field_desc}{'升序' if ascending else '降序'} (含NULL)")
    return (True, "")


# ──────────────────────────────────────────────
# 断言执行器
# ──────────────────────────────────────────────

class Assertor:
    """断言执行器 — 接收 HTTP 响应和断言规则，输出判定结果"""

    def __init__(self, response: Any):
        self.response = response

    def evaluate(
        self, status: int = 200, jsonpath: dict = None
    ) -> list:
        results: list = []

        # 1. 状态码断言
        actual_status = getattr(self.response, "status_code", None)
        passed = actual_status == status
        results.append(AssertionResult(
            rule=f"HTTP {status}",
            passed=passed,
            actual=actual_status,
            expected=status,
            reason="" if passed else f"期望状态码 {status}, 实际 {actual_status}",
        ))
        if not passed:
            results.append(AssertionResult(
                rule="状态码不通过,跳过 JsonPath 断言",
                passed=False,
                reason="前置状态码断言失败",
            ))
            return results

        # 2. JsonPath 断言
        if jsonpath:
            body = self._get_json_body()
            for jp_expr, rule_dict in jsonpath.items():
                self._assert_jsonpath(jp_expr, rule_dict, body, results)

        return results

    def _get_json_body(self) -> Any:
        if isinstance(self.response, dict):
            return self.response
        if hasattr(self.response, "json"):
            try:
                return self.response.json()
            except Exception:
                return {}
        return {}

    def _assert_jsonpath(
        self, jp_expr: str, rule_dict: dict, body: Any, results: list
    ):
        try:
            matches = jp_parse(jp_expr).find(body)
        except Exception as exc:
            results.append(AssertionResult(
                rule=f"JsonPath 解析失败: {jp_expr}",
                passed=False,
                reason=f"表达式语法错误: {exc}",
            ))
            return

        if not matches:
            for matcher, expected in rule_dict.items():
                # not_exists 匹配器：字段不存在 → PASS
                if matcher == "not_exists":
                    results.append(AssertionResult(
                        rule=f"{jp_expr} {matcher} {expected!r}",
                        passed=True,
                        actual=_MISSING,
                        expected=expected,
                        reason="字段确实不存在",
                    ))
                else:
                    results.append(AssertionResult(
                        rule=f"{jp_expr} {matcher} {expected!r}",
                        passed=False,
                        actual=_MISSING,
                        expected=expected,
                        reason="字段不存在",
                    ))
            return

        # 通配符多值处理：* 或 [*] 出现在表达式中时，
        # matches 可能有多个值，收集为列表
        _multi_value_matchers = {
            "sorted_asc", "sorted_desc", "unique",
            "length_eq", "length_gt", "length_lt", "length_lte",
            "not_empty", "is_empty",
        }
        is_multi = "*" in jp_expr or any(
            m in _multi_value_matchers for m in rule_dict
        )

        if is_multi and len(matches) > 1:
            # 多值模式：取所有匹配值的列表
            actual = [m.value for m in matches]
        else:
            # 单值模式：取第一个匹配值
            actual = matches[0].value

        for matcher, expected in rule_dict.items():
            passed, reason = _do_match(matcher, actual, expected)
            results.append(AssertionResult(
                rule=f"{jp_expr} {matcher} {expected!r}",
                passed=passed,
                actual=actual,
                expected=expected,
                reason="" if passed else reason,
            ))


# ──────────────────────────────────────────────
# 旧版自然语言断言兼容（向后兼容，逐步淘汰）
# ──────────────────────────────────────────────

def legacy_assert(response: Any, expect: str) -> AssertionResult:
    """
    解析自然语言 expect 做简易断言（临时兼容，最终全部迁移到结构化断言）。

    支持子集：
      "code=200"                     → HTTP 状态码
      "code=200, list非空"           → 状态码 + not_empty
      "code=200, total>0"            → 状态码 + gt
      "code=200, 有xxx"              → 状态码 + contains
    """
    actual_status = getattr(response, "status_code", None)
    reason = ""
    passed = True

    for segment in expect.split(","):
        segment = segment.strip()
        if "=" in segment and segment.startswith("code"):
            expected = int(segment.split("=", 1)[1].strip())
            if actual_status != expected:
                passed = False
                reason += f"期望状态码 {expected}, 实际 {actual_status} "
        elif ">" in segment:
            left, right = segment.split(">", 1)
            left = left.strip()
            right = float(right.strip())
            body = response.json() if hasattr(response, "json") else (response if isinstance(response, dict) else {})
            val = _jp_get(body, left)
            if val is _MISSING or not isinstance(val, (int, float)) or val <= right:
                passed = False
                reason += f"期望 {left} > {right}, 实际 {val!r} "
        elif "非空" in segment:
            body = response.json() if hasattr(response, "json") else (response if isinstance(response, dict) else {})
            if not body:
                passed = False
                reason += "期望非空 "

    return AssertionResult(
        rule=expect, passed=passed, actual=actual_status, reason=reason.strip()
    )


def _jp_get(body: Any, path: str) -> Any:
    try:
        matches = jp_parse(path).find(body)
        return matches[0].value if matches else _MISSING
    except Exception:
        return _MISSING
