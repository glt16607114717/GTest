"""
gtest 套件编排 — 组织用例、构建依赖图、控制执行顺序

核心概念：
  - Suite: 一组用例（按模块/需求组织）
  - 依赖图: depends_on 指定的前置用例，构建 DAG
  - 失败策略: skip_on_fail（前置失败则跳过后续）、continue_on_fail（继续执行）

用例分类：
  - 无依赖 → 立即执行
  - 有依赖 → 前置通过才执行，失败则跳过
"""

import json
from dataclasses import dataclass, field
from typing import Any
from collections import defaultdict

from core.case import TestCase, CaseResult


class SuiteConfigError(Exception):
    """套件配置错误"""
    pass


@dataclass
class Suite:
    """测试套件"""

    name: str                                    # 套件名称
    adapter: str                                # 适配器名（"rmp" / "aios"）
    cases: list = field(default_factory=list)   # TestCase 列表
    env: str = "dev"                            # 环境标识
    base_url: str = ""                          # 适配器 base_url
    adapter_config: dict = field(default_factory=dict)

    # 失败策略
    fail_fast: bool = False                     # 首个失败即停止
    skip_on_fail: bool = True                   # 前置失败则跳过依赖用例

    # 运行时
    _case_index: dict = field(default_factory=dict, repr=False)
    _dependency_graph: dict = field(default_factory=dict, repr=False)
    _failed_ids: set = field(default_factory=set, repr=False)

    # 结果
    results: list = field(default_factory=list, repr=False)

    # 覆盖矩阵：验收清单（从开发文档第七章提取）
    acceptance_criteria: list = field(default_factory=list)

    # 多账号密码映射（账号名 → 密码）
    # 用于异常报告等多账号流程，每个账号可能有不同密码
    accounts: dict = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str) -> "Suite":
        """从 JSON 文件加载套件"""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        cases = [TestCase.from_dict(c) for c in data.get("cases", [])]
        return cls(
            name=data.get("name", path),
            adapter=data.get("adapter", "rmp"),
            cases=cases,
            env=data.get("env", "dev"),
            base_url=data.get("base_url", ""),
            adapter_config=data.get("adapter_config", {}),
            fail_fast=data.get("fail_fast", False),
            skip_on_fail=data.get("skip_on_fail", True),
            acceptance_criteria=data.get("acceptance_criteria", []),
            accounts=data.get("accounts", {}),
        )

    def build_index(self):
        """构建 ID→用例 索引 + 依赖图"""
        self._case_index = {c.id: c for c in self.cases}

        # 依赖图：case_id → [前置 case_id]
        self._dependency_graph = {}
        for c in self.cases:
            for dep in c.depends_on:
                if dep not in self._case_index:
                    raise SuiteConfigError(
                        f"用例 {c.id} 依赖未定义的用例 {dep}"
                    )
                self._dependency_graph.setdefault(c.id, []).append(dep)

        # 校验循环依赖（DFS 检测）
        if self._has_cycle():
            raise SuiteConfigError("依赖图中存在循环依赖，请检查 depends_on 配置")

    def _has_cycle(self) -> bool:
        """DFS 检测有向图中的环"""
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {cid: WHITE for cid in self._case_index}

        def dfs(node):
            color[node] = GRAY
            for dep in self._dependency_graph.get(node, []):
                if color[dep] == GRAY:
                    return True
                if color[dep] == WHITE and dfs(dep):
                    return True
            color[node] = BLACK
            return False

        return any(dfs(cid) for cid in self._case_index if color[cid] == WHITE)

    def get_dependencies(self, case_id: str) -> list[TestCase]:
        """获取某用例的所有直接前置用例"""
        dep_ids = self._dependency_graph.get(case_id, [])
        return [self._case_index[d] for d in dep_ids]

    def mark_failed(self, case_id: str):
        """标记用例失败，影响后续依赖"""
        self._failed_ids.add(case_id)

    def should_skip(self, case_id: str) -> tuple[bool, str]:
        """
        判断用例是否应该跳过。

        :return: (是否跳过, 原因)
        """
        if case_id not in self._dependency_graph:
            return (False, "")

        failed_deps = self._dependency_graph[case_id]
        for dep in failed_deps:
            if dep in self._failed_ids:
                return (True, f"前置用例 {dep} 失败")

        return (False, "")

    def summary(self) -> dict:
        """套件执行汇总"""
        passed = sum(1 for r in self.results if r.passed and not r.skipped)
        failed = sum(1 for r in self.results if not r.passed and not r.skipped)
        skipped = sum(1 for r in self.results if r.skipped)
        total = len(self.results)
        return {
            "name": self.name,
            "total": total,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "pass_rate": f"{passed / total * 100:.1f}%" if total else "N/A",
            "fail_fast": self.fail_fast,
            "adapter": self.adapter,
            "env": self.env,
        }
