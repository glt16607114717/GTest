"""
gtest 套件执行器 — 驱动整条测试流程

执行流程：
  1. 加载套件 JSON
  2. 初始化适配器（登录）
  3. 构建依赖图
  4. 按拓扑排序执行用例
  5. 每个用例：夹具 → 解析变量 → 发请求 → 断言 → 提取变量
  6. 套件结束：清理夹具 → 生成报告
"""

import logging
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from adapters.base import BaseAdapter, Session
from core.case import CaseResult, TestCase
from core.context import Context
from core.fixtures import FixtureManager
from core.runner import Runner, RunOptions as RunnerOptions
from core.suite import Suite
from core.reporter import Reporter
from core.coverage import CoverageTracker

logger = logging.getLogger("gtest")


# ──────────────────────────────────────────────
# 适配器注册表
# ──────────────────────────────────────────────

_ADAPTERS: dict[str, type[BaseAdapter]] = {}


def register_adapter(name: str, cls: type[BaseAdapter]):
    """注册适配器类（模块加载时自动注册）"""
    _ADAPTERS[name] = cls


def get_adapter(name: str) -> type[BaseAdapter]:
    """获取已注册的适配器类"""
    if name not in _ADAPTERS:
        raise ValueError(
            f"适配器 '{name}' 未注册。已注册: {list(_ADAPTERS.keys())}"
        )
    return _ADAPTERS[name]


# ──────────────────────────────────────────────
# 套件执行器
# ──────────────────────────────────────────────

@dataclass
class RunOptions:
    """全局执行选项"""
    fail_fast: bool = False            # 首个失败即停止
    skip_skipped: bool = True          # 跳过被标记的用例
    output_dir: str = ""               # 报告输出目录
    verbose: bool = False              # 详细日志
    retry: int = 0                     # 失败重试次数
    retry_interval: float = 1.0        # 重试间隔（秒）
    parallel: int = 0                  # 并发数（0=串行）
    coverage_checklist: dict = None    # 验收清单（覆盖率追踪用）


class SuiteRunner:
    """
    套件执行器 — 驱动整套测试流程的 orchestrator。

    用法：
      runner = SuiteRunner("rmp")
      results = runner.run("suites/rmp/test_suite.json")
    """

    def __init__(self, adapter: BaseAdapter, options: RunOptions = None):
        self._adapter = adapter
        self._options = options or RunOptions()
        self._suite: Suite | None = None
        self._context = Context()
        self._fixture_mgr = FixtureManager(adapter, self._context)

        # 把重试参数传给 Runner
        runner_opts = RunnerOptions(
            retry=self._options.retry,
            retry_interval=self._options.retry_interval,
        )
        self._runner = Runner(
            adapter=adapter,
            context=self._context,
            fixture_mgr=self._fixture_mgr,
            options=runner_opts,
        )

        # 覆盖率追踪器
        self._coverage = CoverageTracker(self._options.coverage_checklist or {})

    def run(self, suite_path: str, rmp_docs_meta: dict = None) -> Suite:
        """
        执行套件。

        :param suite_path: 套件 JSON 文件路径
        :return: 执行后的套件对象（含 results）
        """
        # 1. 加载
        self._suite = Suite.from_file(suite_path)
        logger.info(f"加载套件: {self._suite.name} ({len(self._suite.cases)} 条用例)")

        # 2. 初始化适配器（登录）
        logger.info(f"登录适配器: {self._suite.adapter}")
        session = self._adapter.get_session()
        logger.info(f"登录成功: {session.adapter_name}")

        # 3. 构建索引和依赖图
        self._suite.build_index()

        # 3.5 注册覆盖率映射
        for case in self._suite.cases:
            coverage_ids = case._raw.get("coverage", [])
            if coverage_ids:
                self._coverage.register_case(case.id, coverage_ids)

        # 4. 执行
        t_total = time.perf_counter()
        for case in self._suite.cases:
            # 跳过检查
            if self._suite.skip_on_fail:
                skip, reason = self._suite.should_skip(case.id)
                if skip:
                    result = CaseResult(
                        case_id=case.id,
                        name=case.name,
                        passed=True,
                        skipped=True,
                        skip_reason=reason,
                    )
                    self._suite.results.append(result)
                    if self._options.verbose:
                        logger.info(f"  ⏭️ {case.id} — 跳过: {reason}")
                    continue

            if self._options.verbose:
                logger.info(f"  ▶️ 执行: {case.id} — {case.name}")

            result = self._runner.execute(case)
            self._suite.results.append(result)

            # 记录覆盖率
            self._coverage.record_result(case.id, result)

            if not result.passed:
                self._suite.mark_failed(case.id)

            if self._options.verbose:
                icon = "✅" if result.passed else ("⏭️" if result.skipped else "❌")
                logger.info(
                    f"  {icon} {case.id} — {result.passed} ({result.duration_ms:.0f}ms)"
                )

            # fail_fast
            if not result.passed and self._options.fail_fast:
                logger.warning(f"  🛑 fail_fast 触发，停止执行")
                break

        t_total = time.perf_counter() - t_total
        self._suite.summary()["duration_ms"] = t_total * 1000

        # 5. 清理夹具
        errors = self._fixture_mgr.teardown_all()
        if errors:
            for e in errors:
                logger.warning(f"夹具清理异常: {e}")

        # 6. 生成报告
        reporter = Reporter(self._options.output_dir or "")
        json_path, md_path = reporter.generate(self._suite, rmp_docs_meta=rmp_docs_meta)

        # 追加覆盖率表（如果配置了验收清单）
        if self._options.coverage_checklist:
            cov_md = self._coverage.to_markdown()
            with open(md_path, "r", encoding="utf-8") as f:
                existing = f.read()
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(existing.rstrip() + "\n\n---\n\n" + cov_md + "\n")

        logger.info(f"报告已生成: {md_path}")
        if self._options.verbose:
            print(f"\n📄 JSON: {json_path}")
            print(f"📄 Markdown: {md_path}")

        summary = self._suite.summary()
        logger.info(
            f"执行完成: {summary['passed']}/{summary['total']} 通过, "
            f"{summary['failed']} 失败, {summary['skipped']} 跳过"
        )

        return self._suite

    @property
    def suite(self) -> Suite | None:
        return self._suite

    @property
    def context(self) -> Context:
        return self._context
