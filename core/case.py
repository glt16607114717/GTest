"""
gtest 用例数据模型 — 一条用例在框架中的标准结构

从 JSON/YAML 加载，映射为 TestCase 对象。
"""

from dataclasses import dataclass, field
from typing import Any
import json


@dataclass
class TestCase:
    """单条测试用例"""

    # ── 身份标识 ──
    id: str                                    # 用例 ID，套件内唯一（如 "S01"）
    name: str                                  # 用例名称

    # ── 请求定义 ──
    url: str                                   # 接口路径（可含 ${var}）
    method: str = "GET"                        # HTTP 方法

    # ── 断言（二选一，结构化优先）──
    assert_status: int = 200                   # 期望 HTTP 状态码
    assert_jsonpath: dict = field(default_factory=dict)  # JsonPath 断言
    assert_legacy: str = ""                    # 自然语言断言（兼容）
    db_assert: list = field(default_factory=list)        # 数据库断言

    # ── 请求参数（三选一）──
    params: dict = field(default_factory=dict)      # GET query / POST body
    headers: dict = field(default_factory=dict)     # 自定义请求头
    files: dict = field(default_factory=dict)       # 文件上传

    # ── 账号切换 ──
    account: str = ""                               # 指定登录账号（空=用套件默认账号）

    # ── 数据流 ──
    extract: dict = field(default_factory=dict)     # 响应提取 {"var": "$.data.id"}
    depends_on: list = field(default_factory=list)  # 依赖的用例 ID

    # ── 夹具 ──
    fixtures: list = field(default_factory=list)    # 夹具名列表

    # ── 元数据 ──
    tags: list = field(default_factory=list)        # 标签（如 "regression"）
    description: str = ""                            # 详细描述

    # ── 运行时状态（不由用户填写）──
    _raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, data: dict) -> "TestCase":
        """从 dict 构造用例，兼容多种字段名"""

        # 合法字段白名单（用户可写的顶级 key）
        _KNOWN_KEYS = {
            "id", "name", "url", "method",
            "assert", "expect", "assert_legacy", "assert_status", "assert_jsonpath",
            "db_assert",
            "params", "headers", "files",
            "account",
            "extract", "depends_on",
            "fixtures",
            "tags", "description",
            "retry",          # 异步等待重试（如导出轮询）
            "skip",           # 是否跳过该用例
            "steps",          # 前端/桌面多步用例（web/electron 适配器，PageStepMixin.execute_case 读 _raw.steps）
        }

        # 断言可以写成两种格式，统一映射
        assert_block = data.get("assert", {})
        assert_legacy = data.get("expect", "") or data.get("assert_legacy", "")

        # 未知字段告警
        unknown_keys = set(data.keys()) - _KNOWN_KEYS - {"_raw"}
        if unknown_keys:
            import logging
            logger = logging.getLogger("gtest.case")
            for key in sorted(unknown_keys):
                logger.warning(
                    f"用例 '{data.get('id', '?')}' 包含未知字段 '{key}'，"
                    f"将被静默忽略。请检查是否拼写错误（如 'asert' → 'assert'）。"
                )

        return cls(
            id=str(data["id"]),
            name=data.get("name", data["id"]),
            url=data.get("url", ""),
            method=data.get("method", "GET").upper(),
            assert_status=assert_block.get("status", data.get("assert_status", 200)),
            assert_jsonpath=assert_block.get("jsonpath", data.get("assert_jsonpath", {})),
            assert_legacy=assert_legacy,
            db_assert=data.get("db_assert", []),
            params=data.get("params", {}),
            headers=data.get("headers", {}),
            files=data.get("files", {}),
            account=data.get("account", ""),
            extract=data.get("extract", {}),
            depends_on=data.get("depends_on", []),
            fixtures=data.get("fixtures", []),
            tags=data.get("tags", []),
            description=data.get("description", ""),
            _raw=data,
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "method": self.method,
            "assert": {
                "status": self.assert_status,
                "jsonpath": self.assert_jsonpath,
            },
            "params": self.params,
            "account": self.account,
            "extract": self.extract,
            "depends_on": self.depends_on,
            "fixtures": self.fixtures,
            "tags": self.tags,
        }

    @property
    def has_structured_assert(self) -> bool:
        """是否有结构化断言（否则回退到自然语言）"""
        return bool(self.assert_jsonpath) or self.assert_status != 200


@dataclass
class CaseResult:
    """单条用例的执行结果"""
    case_id: str
    name: str
    passed: bool
    duration_ms: float = 0.0
    status_code: int = 0
    assertions: list = field(default_factory=list)   # list[AssertionResult.to_dict()]
    db_assertions: list = field(default_factory=list)  # list[DbAssertionResult.to_dict()]
    extracted_vars: dict = field(default_factory=dict)
    error: str = ""                                   # 非断言失败时的异常信息
    skipped: bool = False                             # 是否被跳过（依赖失败）
    skip_reason: str = ""
    raw_result: Any = None                            # 原始适配器结果（前端测试的 WebStepResult）

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "name": self.name,
            "passed": self.passed,
            "duration_ms": round(self.duration_ms, 1),
            "status_code": self.status_code,
            "assertions": self.assertions,
            "db_assertions": self.db_assertions,
            "extracted_vars": self.extracted_vars,
            "error": self.error,
            "skipped": self.skipped,
            "skip_reason": self.skip_reason,
        }
