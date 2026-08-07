"""
gtest 报告器 — 对齐 RMP-docs 团队标准格式

输出双格式：
  reports/{suite_name}_{timestamp}.json   — 结构化数据（机器可读）
  reports/{suite_name}_{timestamp}.md     — 团队标准格式（人可读）

同时支持自动同步到 RMP-docs：
  D:\\workspace\\RMP-docs\\self-test-report\\{模块}\\{需求名}\\TEST-REPORT-{YYYY-MM-DD}-{需求名}.md

Markdown 报告七大章节（对齐团队模板）：
  一、验证总览（FR 功能点表）
  二、全链路调用链审查（如有）
  三、缺陷清单（按严重级别）
  四、已确认的合理偏差（如有）
  五、已实现且通过的功能点
  六、待验证项（如有）
  七、验证结论
"""

import json
import os
from datetime import datetime
from pathlib import Path

from core.suite import Suite


# RMP-docs 仓库路径
RMP_DOCS_ROOT = Path("D:/workspace/RMP-docs")
RMP_DOCS_REPORT_DIR = RMP_DOCS_ROOT / "self-test-report"


class Reporter:
    """测试报告生成器 — 对齐 RMP-docs 团队标准格式"""

    def __init__(self, output_dir: str = None):
        self._output_dir = Path(
            output_dir or os.path.join(os.path.dirname(__file__), "..", "reports")
        )

    def generate(
        self,
        suite: Suite,
        rmp_docs_meta: dict = None,
    ) -> tuple[str, str]:
        """
        为套件生成 JSON + Markdown 两份报告。

        :param suite: 执行完的套件对象
        :param rmp_docs_meta: RMP-docs 同步元数据，格式：
            {
                "module": "10-设备管理",           # 模块目录
                "feature": "机器人路由信息查看",      # 需求名
                "tapd_url": "https://...",          # TAPD 链接
                "tapd_id": "1166680814001012094",   # TAPD ID
                "backend_dev": "桂良涛",             # 后端开发
                "frontend_dev": "李现成",            # 前端开发
                "test_type": "首轮测试",             # 测试类型
                "verify_branch": "feature/xxx",     # 验证分支
                "sync_to_rmp_docs": True,           # 是否同步到 RMP-docs
            }
        :return: (json_path, md_path)
        """
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        suite_name = suite.name.replace(" ", "_")
        json_path = self._output_dir / f"{suite_name}_{ts}.json"
        md_path = self._output_dir / f"{suite_name}_{ts}.md"

        # 组装完整报告数据
        report = self._build_report(suite)

        # 写入 JSON
        json_path.parent.mkdir(parents=True, exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        # 写入 Markdown（RMP-docs 格式）
        md_content = self._render_markdown(report, suite, rmp_docs_meta)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(md_content)

        # 同步到 RMP-docs（如果指定了元数据）
        rmp_docs_path = None
        if rmp_docs_meta and rmp_docs_meta.get("sync_to_rmp_docs"):
            rmp_docs_path = self._sync_to_rmp_docs(suite, report, rmp_docs_meta)

        return (str(json_path), str(md_path))

    # ──────────────────────────────────────────────
    # 结构化数据组装
    # ──────────────────────────────────────────────

    def _build_report(self, suite: Suite) -> dict:
        """组装结构化报告"""
        summary = suite.summary()

        passed_assertions = 0
        failed_assertions = 0
        failed_cases_detail = []

        for r in suite.results:
            for a in r.assertions:
                if a["passed"]:
                    passed_assertions += 1
                else:
                    failed_assertions += 1
            if not r.passed or r.error:
                failed_cases_detail.append({
                    "case_id": r.case_id,
                    "name": r.name,
                    "passed": r.passed,
                    "error": r.error,
                    "status_code": r.status_code,
                    "duration_ms": r.duration_ms,
                    "skipped": r.skipped,
                    "skip_reason": r.skip_reason,
                    "assertions": r.assertions,
                    "db_assertions": r.db_assertions,
                })

        return {
            "meta": {
                "suite": suite.name,
                "adapter": suite.adapter,
                "env": suite.env,
                "generated_at": datetime.now().isoformat(),
                "duration_ms": sum(r.duration_ms for r in suite.results),
            },
            "summary": summary,
            "assertions": {
                "passed": passed_assertions,
                "failed": failed_assertions,
            },
            "results": [r.to_dict() for r in suite.results],
            "failures": failed_cases_detail,
        }

    # ──────────────────────────────────────────────
    # Markdown 渲染 — 对齐 RMP-docs 七大章节
    # ──────────────────────────────────────────────

    def _render_markdown(
        self, report: dict, suite: Suite, rmp_docs_meta: dict = None
    ) -> str:
        """渲染 Markdown 报告（RMP-docs 团队标准格式）"""
        meta = report["meta"]
        summary = report["summary"]
        meta_info = rmp_docs_meta or {}
        today = datetime.now().strftime("%Y-%m-%d")

        # ── 头部标题 ──
        feature_name = meta_info.get("feature", meta["suite"])
        lines = [
            f"# {feature_name} — 测试验证报告",
            "",
        ]

        # ── 头部信息表 ──
        lines += self._render_header_table(meta, summary, meta_info, today)

        # ── 分隔线 ──
        lines += ["---", ""]

        # ── 一、验证总览 ──
        lines += self._render_section_1_overview(suite)

        # ── 二、缺陷清单（按严重级别）──
        lines += self._render_section_3_defects(report)

        # ── 三、已实现且通过的功能点 ──
        lines += self._render_section_5_passed(suite)

        # ── 四、断言详情 ──
        lines += self._render_section_assertion_details(suite)

        # ── 四.五、覆盖矩阵 ──
        lines += self._render_section_coverage_matrix(suite)

        # ── 五、验证结论 ──
        lines += self._render_section_7_conclusion(summary, meta_info)

        return "\n".join(lines)

    def _render_header_table(
        self, meta: dict, summary: dict, meta_info: dict, today: str
    ) -> list[str]:
        """渲染头部信息表"""
        tapd_url = meta_info.get("tapd_url", "")
        tapd_id = meta_info.get("tapd_id", "")
        tapd_cell = f"[{meta_info.get('feature', '')}]({tapd_url})（ID: {tapd_id}）" if tapd_url else meta_info.get("feature", "-")

        backend_dev = meta_info.get("backend_dev", "桂良涛")
        frontend_dev = meta_info.get("frontend_dev", "-")
        test_type = meta_info.get("test_type", "接口自动化测试")
        verify_branch = meta_info.get("verify_branch", "-")

        total = summary["total"]
        failed = summary["failed"]
        conclusion = "✅ 通过" if failed == 0 else "❌ 不通过"
        conclusion_detail = f"{summary['passed']}/{total} 用例通过"

        return [
            "| 项目 | 内容 |",
            "|------|------|",
            f"| 需求 TAPD | {tapd_cell} |",
            f"| 后端开发 | {backend_dev} |",
            f"| 前端开发 | {frontend_dev} |",
            f"| 测试类型 | {test_type} |",
            f"| 验证分支 | `{verify_branch}` |",
            f"| 验证日期 | {today} |",
            f"| **总体结论** | **{conclusion}**（{conclusion_detail}） |",
            "",
        ]

    def _render_section_1_overview(self, suite: Suite) -> list[str]:
        """一、验证总览 — FR 功能点表"""
        lines = [
            "## 一、验证总览",
            "",
            "| 用例ID | 功能点 | 实现状态 | 结论 |",
            "|--------|--------|---------|------|",
        ]

        for r in suite.results:
            icon = "✅" if r.passed else ("⏭️" if r.skipped else "❌")
            status = "✅ 已实现" if r.passed else ("⏭️ 跳过" if r.skipped else "❌ 失败")
            conclusion = f"✅ 通过" if r.passed else (f"⏭️ 跳过（{r.skip_reason}）" if r.skipped else f"❌ 失败")
            lines.append(f"| {r.case_id} | {r.name} | {status} | {conclusion} |")

        lines.append("")
        return lines

    def _render_section_3_defects(self, report: dict) -> list[str]:
        """二、缺陷清单（按严重级别）"""
        failures = report["failures"]
        if not failures:
            return [
                "## 二、缺陷清单（按严重级别）",
                "",
                "> 无缺陷。所有用例均通过。 ✅",
                "",
            ]

        lines = [
            "## 二、缺陷清单（按严重级别）",
            "",
        ]

        # 按严重程度分类
        for fail in failures:
            case_id = fail["case_id"]
            name = fail["name"]
            error = fail.get("error", "未知错误")

            # 判断严重级别
            if fail.get("status_code", 0) >= 500 or "HTML 错误页" in error:
                level_icon = "🔴"
                level = "P0"
            elif "断言失败" in error:
                level_icon = "🟠"
                level = "P1"
            else:
                level_icon = "🟡"
                level = "P2"

            lines.append(f"### {level_icon} {level}-{case_id} {name}")
            lines.append("")
            lines.append("| 项 | 内容 |")
            lines.append("|----|------|")
            lines.append(f"| 级别 | {level_icon} {level} |")
            lines.append(f"| 用例ID | {case_id} |")
            lines.append(f"| HTTP 状态码 | {fail.get('status_code', '-')} |")
            lines.append(f"| 错误信息 | {error[:200]} |")
            lines.append(f"| 耗时 | {fail['duration_ms']:.1f} ms |")
            lines.append(f"| 状态 | ❌ 待修复 |")
            lines.append("")

        return lines

    def _render_section_5_passed(self, suite: Suite) -> list[str]:
        """三、已实现且通过的功能点"""
        passed_cases = [r for r in suite.results if r.passed]
        if not passed_cases:
            return [
                "## 三、已实现且通过的功能点",
                "",
                "> 无通过用例。",
                "",
            ]

        lines = [
            "## 三、已实现且通过的功能点",
            "",
            "| 功能点 | HTTP 状态码 | 耗时 | 验证结论 |",
            "|--------|------------|------|---------|",
        ]

        for r in passed_cases:
            lines.append(
                f"| {r.case_id} {r.name} | {r.status_code} | "
                f"{r.duration_ms:.0f} ms | ✅ 通过 |"
            )

        lines.append("")
        return lines

    def _render_section_assertion_details(self, suite: Suite) -> list[str]:
        """四、断言详情（展开所有断言）"""
        lines = [
            "---",
            "",
            "## 四、断言详情",
            "",
        ]

        for r in suite.results:
            status_icon = "✅" if r.passed else ("⏭️" if r.skipped else "❌")
            lines.append(f"### {status_icon} {r.case_id} — {r.name}")
            lines.append("")

            if r.assertions:
                lines.append("| 规则 | 实际值 | 期望值 | 结果 |")
                lines.append("|------|--------|--------|------|")
                for a in r.assertions:
                    actual_val = repr(a.get("actual", "")).replace("|", "\\|")
                    expected_val = repr(a.get("expected", "")).replace("|", "\\|")
                    icon = "✅" if a["passed"] else "❌"
                    lines.append(f"| {a['rule']} | {actual_val} | {expected_val} | {icon} |")
                lines.append("")

            if r.db_assertions:
                lines.append("**数据库断言：**")
                lines.append("")
                for db in r.db_assertions:
                    icon = "✅" if db["passed"] else "❌"
                    lines.append(f"- {icon} {db['name']}")
                    if not db["passed"]:
                        lines.append(f"  - 错误: {db.get('error', '')}")
                lines.append("")

            if r.extracted_vars:
                lines.append(
                    f"**提取变量**: `{json.dumps(r.extracted_vars, ensure_ascii=False)}`"
                )
                lines.append("")

        return lines

    def _render_section_coverage_matrix(self, suite: Suite) -> list[str]:
        """四.五、覆盖矩阵 — 验收清单 × 测试用例对照

        从套件元数据读取 acceptance_criteria（验收清单），
        从用例读取 coverage 字段（关联的验收清单编号），
        生成对照表。
        """
        criteria = getattr(suite, "acceptance_criteria", None)
        if not criteria:
            return ["<!-- 覆盖矩阵：套件未配置 acceptance_criteria，跳过 -->", ""]

        # 收集所有被覆盖的验收清单 ID
        covered_ids: set = set()
        for case in suite.cases:
            for cid in (case._raw.get("coverage") or []):
                covered_ids.add(cid)

        lines = [
            "## 四.五、覆盖矩阵",
            "",
            "验收清单每条对应测试用例 ID，标记覆盖状态：",
            "",
            "| 验收清单 | 描述 | 覆盖用例 | 状态 |",
            "|----------|------|----------|------|",
        ]

        for item in criteria:
            cid = item.get("id", "")
            desc = item.get("description", "")
            if cid in covered_ids:
                # 找覆盖它的用例
                covering_cases = [
                    c.id for c in suite.cases
                    if cid in (c._raw.get("coverage") or [])
                ]
                status = "✅ 已覆盖"
                coverage_str = ", ".join(covering_cases)
            else:
                status = "❌ 未覆盖"
                coverage_str = "-"
            lines.append(f"| {cid} | {desc} | {coverage_str} | {status} |")

        lines.append("")
        return lines

    def _render_section_7_conclusion(
        self, summary: dict, meta_info: dict
    ) -> list[str]:
        """五、验证结论"""
        total = summary["total"]
        passed = summary["passed"]
        failed = summary["failed"]
        skipped = summary["skipped"]

        if failed == 0 and skipped == 0:
            judgment = "✅ 通过"
            detail = f"全部 {total} 条用例通过。"
        elif failed > 0:
            judgment = "❌ 不通过"
            detail = f"{failed} 条用例失败，需修复后重新执行。"
        else:
            judgment = "⚠️ 部分通过"
            detail = f"{passed}/{total} 通过，{skipped} 条跳过。"

        lines = [
            "---",
            "",
            "## 五、验证结论",
            "",
            f"### 总体判定：{judgment}",
            "",
            detail,
            "",
        ]

        if failed == 0:
            lines.append("**已通过功能点：**")
            lines.append("")
            for r in summary.get("_passed_cases", []):
                lines.append(f"- {r}")
            lines.append("")

        lines += [
            "### 下一步",
            "",
        ]
        if failed > 0:
            lines.append("修复失败用例后重新执行测试。")
        else:
            lines.append("需求交付完成，可进入提交流程。")
        lines.append("")

        # 署名
        backend_dev = meta_info.get("backend_dev", "桂良涛")
        today = datetime.now().strftime("%Y-%m-%d")
        lines += [
            "---",
            "",
            f"*审查人：{backend_dev}（接口自动化测试）*",
            f"*审查日期：{today}*",
        ]

        return lines

    # ──────────────────────────────────────────────
    # RMP-docs 同步
    # ──────────────────────────────────────────────

    def _sync_to_rmp_docs(
        self, suite: Suite, report: dict, meta_info: dict
    ) -> str:
        """
        同步报告到 RMP-docs 团队仓库。

        路径：self-test-report/{模块}/{需求名}/TEST-REPORT-{YYYY-MM-DD}-{需求名}.md
        """
        module = meta_info.get("module", "")
        feature = meta_info.get("feature", suite.name)
        today = datetime.now().strftime("%Y-%m-%d")

        if not module:
            return ""

        # 构造目标目录
        target_dir = RMP_DOCS_REPORT_DIR / module / feature
        target_dir.mkdir(parents=True, exist_ok=True)

        # 文件名
        safe_feature = feature.replace("/", "-").replace("\\", "-")
        filename = f"TEST-REPORT-{today}-{safe_feature}.md"
        target_path = target_dir / filename

        # 渲染 Markdown（复用上面的渲染逻辑）
        md_content = self._render_markdown(report, suite, meta_info)

        with open(target_path, "w", encoding="utf-8") as f:
            f.write(md_content)

        return str(target_path)
