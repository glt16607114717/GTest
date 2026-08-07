"""
gtest 单用例执行器 — 执行一条测试用例的完整流程

执行步骤：
  1. 检查前置依赖是否满足（跳过策略）
  2. 注入夹具数据到上下文
  3. 解析 ${var} → 实际参数
  4. 发送 HTTP 请求
  5. 执行断言（结构化 → 自然语言兼容）
  6. 提取响应变量到上下文
  7. 记录结果
"""

import time
import logging
import traceback
from dataclasses import dataclass, field
from typing import Any

from core.case import TestCase, CaseResult
from core.assertor import Assertor, legacy_assert
from core.context import Context, ResolveError, ExtractError
from core.fixtures import FixtureManager
from core.http_utils import parse_response

logger = logging.getLogger("gtest.runner")


class ExecutionError(Exception):
    """用例执行过程中发生的非断言错误（如网络异常）"""
    pass


@dataclass
class RunOptions:
    """执行配置"""
    skip_skipped: bool = True       # 跳过被标记为 skipped 的用例
    stop_on_error: bool = False     # 执行器层级的"首个失败即停"（套件层也有）
    retry: int = 0                  # 失败重试次数
    retry_interval: float = 1.0     # 重试间隔（秒）


class Runner:
    """
    单用例执行器 — 持有适配器和运行时状态。

    由 SuiteRunner 调用，一次创建一个 Runner 实例。
    """

    def __init__(
        self,
        adapter: Any,                    # BaseAdapter 实例
        context: Context,
        fixture_mgr: FixtureManager,
        options: RunOptions = None,
    ):
        self._adapter = adapter
        self._context = context
        self._fixture_mgr = fixture_mgr
        self._options = options or RunOptions()

    def execute(self, case: TestCase) -> CaseResult:
        """
        执行单条用例，返回结果。

        支持失败重试（由 self._options.retry 控制）。
        不抛出异常（除非是框架内部致命错误），所有错误都记录在 CaseResult 中。
        """
        if self._options.retry > 0:
            return self._execute_with_retry(case)
        return self._execute_once(case)

    def _execute_with_retry(self, case: TestCase) -> CaseResult:
        """带重试的执行"""
        from core.retry import with_retry, _is_retryable

        max_attempts = self._options.retry + 1
        delay = self._options.retry_interval

        last_result = None
        for attempt in range(1, max_attempts + 1):
            last_result = self._execute_once(case)
            if last_result.passed:
                if attempt > 1:
                    logger.info(f"  🔄 第 {attempt} 次重试成功")
                return last_result

            # 不可重试的错误直接返回
            if not _is_retryable(last_result.error or ""):
                return last_result

            if attempt < max_attempts:
                logger.debug(
                    f"  🔄 用例未通过（第 {attempt}/{max_attempts}），"
                    f"{delay:.1f}s 后重试"
                )
                time.sleep(delay)
                delay *= 1.5

        return last_result

    def _execute_once(self, case: TestCase) -> CaseResult:
        """执行一次用例"""
        t0 = time.perf_counter()
        result = CaseResult(
            case_id=case.id,
            name=case.name,
            passed=False,
        )

        try:
            # 1. 确保夹具就绪
            self._fixture_mgr.ensure_all(case.fixtures)

            # 2. 解析变量替换
            resolved_params = self._context.resolve(case.params)
            resolved_url = self._context.resolve(case.url)
            resolved_headers = self._context.resolve(case.headers)

            # 3. 发送请求
            resp = self._adapter.send_request(
                url=resolved_url,
                method=case.method,
                params=resolved_params,
                headers=resolved_headers,
                files=case.files,
                account=getattr(case, 'account', None),
            )
            result.status_code = resp.status_code

            # 4. 解析响应体（JSON 优先，HTML 错误页走 extract_error）
            parsed = parse_response(resp)

            if not parsed["ok"]:
                # 状态码匹配但 body 解析失败（如 HTML 错误页）
                # 对于反向用例（期望 4xx/5xx），服务端返回 HTML 错误页是正常的
                # 只做状态码断言，跳过 JsonPath 断言
                if parsed.get("is_html_error"):
                    err = parsed.get("error", {})
                    logger.info(
                        f"HTTP {resp.status_code} 非 JSON 响应（HTML 错误页），"
                        f"提取错误: code={err.get('code', 0)}, "
                        f"message={err.get('message', '')[:100]}"
                    )
                else:
                    err = parsed.get("error", {})
                    logger.info(
                        f"HTTP {resp.status_code} 非 JSON 响应，"
                        f"内容: {err.get('message', '')[:100]}"
                    )

                # 只做状态码断言（body 无 JSON，无法做 JsonPath 断言）
                from core.assertor import AssertionResult
                status_passed = resp.status_code == case.assert_status
                result.assertions = [AssertionResult(
                    rule=f"HTTP {case.assert_status}",
                    passed=status_passed,
                    actual=resp.status_code,
                    expected=case.assert_status,
                    reason="" if status_passed else f"期望状态码 {case.assert_status}, 实际 {resp.status_code}",
                ).to_dict()]
                result.passed = status_passed
                if not status_passed:
                    result.error = f"状态码不通过: 期望 {case.assert_status}, 实际 {resp.status_code}"
                result.duration_ms = (time.perf_counter() - t0) * 1000
                return result

            body = parsed["json"]

            # 5. 执行断言
            assertions = self._run_assertions(case, resp, body)
            result.assertions = assertions
            all_passed = all(a["passed"] for a in assertions)
            result.passed = all_passed

            if not all_passed:
                failed_rules = [a["rule"] for a in assertions if not a["passed"]]
                result.error = f"断言失败: {'; '.join(failed_rules)}"

            # 6. 数据库断言（仅 HTTP 断言通过后才执行）
            if all_passed and case.db_assert:
                db_results = self._run_db_assertions(case, body)
                result.db_assertions = [r.to_dict() for r in db_results]
                db_all_passed = all(r.passed for r in db_results)
                if not db_all_passed:
                    result.passed = False
                    failed_db = [r.name for r in db_results if not r.passed]
                    result.error = f"DB断言失败: {'; '.join(failed_db)}"

            # 7. 提取响应变量
            if case.extract:
                try:
                    self._context.extract(body, case.extract)
                    result.extracted_vars = {
                        k: self._context.get(k) for k in case.extract
                    }
                except ExtractError as exc:
                    result.error = f"变量提取失败: {exc}"
                    result.passed = False

        except ExecutionError as exc:
            result.error = str(exc)
            result.passed = False
        except ResolveError as exc:
            result.error = f"变量解析失败: {exc}"
            result.passed = False
        except Exception as exc:
            result.error = f"执行异常: {traceback.format_exc()}"
            result.passed = False

        result.duration_ms = (time.perf_counter() - t0) * 1000
        return result

    def _run_assertions(
        self, case: TestCase, resp: Any, body: Any
    ) -> list[dict]:
        """执行断言，返回结构化断言结果列表"""
        if case.assert_legacy:
            # 自然语言兼容模式
            r = legacy_assert(resp, case.assert_legacy)
            return [r.to_dict()]

        # 结构化断言模式 — 先解析断言中的 ${var}
        resolved_jsonpath = self._context.resolve(case.assert_jsonpath) if case.assert_jsonpath else None

        assertor = Assertor(resp)
        results = assertor.evaluate(
            status=case.assert_status,
            jsonpath=resolved_jsonpath,
        )
        return [r.to_dict() for r in results]

    def _run_db_assertions(self, case: TestCase, body: Any) -> list:
        """执行数据库断言"""
        from core.db_assertor import DbAssertor
        db_assertor = DbAssertor(context=self._context)
        return db_assertor.evaluate(case.db_assert)
