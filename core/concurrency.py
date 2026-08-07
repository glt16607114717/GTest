"""
gtest 并发执行器 — 无依赖用例并发跑

策略：
  1. 按依赖图分层：每层内无依赖关系的用例可以并发
  2. 层与层之间串行（保证数据传递顺序）
  3. 并发数由 config.execution.parallel 控制（0 = 不并发）
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from core.case import CaseResult, TestCase
from core.runner import Runner, RunOptions
from core.suite import Suite

logger = logging.getLogger("gtest.concurrency")


class ConcurrentRunner:
    """
    并发执行器 — 替代套件执行器的逐条串行执行。

    用法：替换 SuiteRunner 中的执行循环。
    """

    def __init__(
        self,
        runner: Runner,
        max_workers: int = 4,
    ):
        self._runner = runner
        self._max_workers = max_workers

    def execute_suite(self, suite: Suite) -> list:
        """
        并发执行套件中的所有用例。

        依赖图分层：每层内无依赖关系的用例并发执行，层间串行。

        :return: CaseResult 列表
        """
        if self._max_workers <= 1:
            # 不并发，退回串行
            return self._execute_serial(suite)

        # 计算拓扑层级
        layers = self._build_layers(suite)
        results: list = []

        for layer_idx, layer_cases in enumerate(layers):
            logger.info(
                f"  层级 {layer_idx + 1}/{len(layers)}: "
                f"{len(layer_cases)} 条用例并发执行"
            )

            layer_results = self._execute_layer(layer_cases)
            results.extend(layer_results)

            # 标记失败的用例 ID
            for r in layer_results:
                if not r.passed and not r.skipped:
                    suite.mark_failed(r.case_id)

        return results

    def _build_layers(self, suite: Suite) -> list[list[TestCase]]:
        """
        按依赖图分层（拓扑排序）。

        返回 [[无依赖的用例], [依赖第一层的用例], ...]
        """
        layers: list[list[TestCase]] = []
        remaining = {c.id: c for c in suite.cases}
        completed: set = set()  # 已完成的用例 ID

        while remaining:
            # 找出所有依赖已满足的用例
            ready = []
            for cid, case in remaining.items():
                deps = suite._dependency_graph.get(cid, [])
                if all(d in completed for d in deps):
                    ready.append(case)

            if not ready:
                # 有循环依赖（理论上被 Suite._has_cycle 拦截，这里兜底）
                logger.warning("依赖图无法继续推进，可能残留循环依赖")
                layers.append(list(remaining.values()))
                break

            layers.append(ready)
            for case in ready:
                completed.add(case.id)
                del remaining[case.id]

        return layers

    def _execute_layer(self, cases: list) -> list:
        """并发执行一层中的用例"""
        if len(cases) == 1:
            return [self._runner.execute(cases[0])]

        results: list = []
        with ThreadPoolExecutor(max_workers=min(self._max_workers, len(cases))) as pool:
            futures = {pool.submit(self._runner.execute, c): c for c in cases}
            for future in as_completed(futures):
                case = futures[future]
                try:
                    result = future.result()
                    results.append(result)
                except Exception as exc:
                    logger.error(f"并发执行异常 {case.id}: {exc}")
                    results.append(CaseResult(
                        case_id=case.id,
                        name=case.name,
                        passed=False,
                        error=str(exc),
                    ))
        return results

    def _execute_serial(self, suite: Suite) -> list:
        """串行执行（兼容回退）"""
        results = []
        for case in suite.cases:
            results.append(self._runner.execute(case))
        return results
