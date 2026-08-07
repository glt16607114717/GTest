"""
gtest 覆盖率追踪 — 用例 ↔ 验收清单双向绑定

核心能力：
  1. 用例声明验收点 ID（如 "F-003"），执行后标记该验收点为"已测"
  2. 跑完生成覆盖率表：哪些验收点已测、哪些未测
  3. 输出到报告，方便和开发文档对照

用例格式：
  {
    "id": "S01",
    "coverage": ["F-001", "F-002"],
    ...
  }

验收清单格式（从开发文档提取）：
  {
    "F-001": "客户列表分页查询",
    "F-002": "客户按名称筛选",
    "F-003": "客户新增",
    ...
  }
"""

import json
import logging
from typing import Any

from core.case import CaseResult

logger = logging.getLogger("gtest.coverage")


class CoverageTracker:
    """覆盖率追踪器 — 记录验收点的测试状态"""

    def __init__(self, checklist: dict[str, str] = None):
        """
        :param checklist: 验收清单 {"F-001": "功能点描述", ...}
        """
        self._checklist = checklist or {}           # id → 描述
        self._covered: dict[str, list[str]] = {}    # id → [通过的用例ID列表]
        self._failed_map: dict[str, str] = {}       # id → 失败的用例ID
        self._total = len(self._checklist)

    def register_case(self, case_id: str, coverage_ids: list[str]):
        """注册用例关联的验收点"""
        for cid in coverage_ids:
            self._covered.setdefault(cid, []).append(case_id)

    def record_result(self, case_id: str, result: CaseResult):
        """记录用例执行结果，更新验收点状态"""
        # 找到该用例关联的所有验收点
        for cid, case_ids in self._covered.items():
            if case_id in case_ids:
                if not result.passed:
                    self._failed_map[cid] = case_id

    def get_coverage(self) -> dict:
        """
        获取覆盖率统计。

        :return: {
            "total": 10,
            "covered": 7,
            "uncovered": 3,
            "rate": "70.0%",
            "details": [
                {"id": "F-001", "description": "...", "status": "passed", "cases": ["S01"]},
                {"id": "F-002", "description": "...", "status": "failed", "cases": ["S02"], "failed_by": "S02"},
                {"id": "F-003", "description": "...", "status": "not_covered", "cases": []},
            ]
        }
        """
        details = []
        covered_count = 0

        for cid, desc in self._checklist.items():
            case_ids = self._covered.get(cid, [])
            if not case_ids:
                status = "not_covered"
            elif cid in self._failed_map:
                status = "failed"
            else:
                status = "passed"
                covered_count += 1

            detail = {
                "id": cid,
                "description": desc,
                "status": status,
                "cases": case_ids,
            }
            if cid in self._failed_map:
                detail["failed_by"] = self._failed_map[cid]
            details.append(detail)

        rate = f"{covered_count / self._total * 100:.1f}%" if self._total else "N/A"
        return {
            "total": self._total,
            "covered": covered_count,
            "uncovered": self._total - covered_count,
            "rate": rate,
            "details": details,
        }

    def to_markdown(self) -> str:
        """生成覆盖率 Markdown 表格"""
        cov = self.get_coverage()
        lines = [
            "## 验收覆盖率",
            "",
            "| 指标 | 值 |",
            "|------|-----|",
            f"| 总验收点 | {cov['total']} |",
            f"| 已覆盖 | {cov['covered']} ✅ |",
            f"| 未覆盖 | {cov['uncovered']} ❌ |",
            f"| 覆盖率 | {cov['rate']} |",
            "",
            "| 验收点 | 描述 | 状态 | 关联用例 |",
            "|--------|------|------|---------|",
        ]

        for d in cov["details"]:
            status_icon = {"passed": "✅", "failed": "❌", "not_covered": "⬜"}.get(d["status"], "❓")
            cases_str = ", ".join(d["cases"]) if d["cases"] else "-"
            desc = d["description"][:40] + "..." if len(d["description"]) > 40 else d["description"]
            lines.append(f"| {d['id']} | {desc} | {status_icon} {d['status']} | {cases_str} |")

        return "\n".join(lines)

    def to_dict(self) -> dict:
        return self.get_coverage()
