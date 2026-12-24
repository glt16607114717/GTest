"""
PageStepMixin — 渲染进程(Page)通用步骤处理器

从 web/adapter.py 抽取，供 web 与 electron 适配器共用。
约定：宿主类（混入方）必须提供：
  self._page          — Playwright Page 对象（渲染进程）
  self._console_errors — 控制台错误收集列表
  self._intercepted    — 网络请求收集列表
  self.base_url       — 页面源（electron 场景可为空串）
"""

import logging
import time
from typing import Any, Optional
from dataclasses import dataclass, field

logger = logging.getLogger("gtest.steps")


@dataclass
class WebStepResult:
    """单条前端操作的执行结果"""
    step_name: str
    passed: bool
    actual: Any = None
    error: str = ""
    duration_ms: float = 0.0
    console_errors: list = field(default_factory=list, repr=False)
    intercepted_requests: list = field(default_factory=list, repr=False)
    screenshot_path: str = None  # 失败时的自动截图路径

    def to_dict(self) -> dict:
        return {
            "step": self.step_name,
            "passed": self.passed,
            "actual": str(self.actual) if self.actual is not None else "",
            "error": self.error,
            "duration_ms": round(self.duration_ms, 1),
            "console_errors": self.console_errors,
            "intercepted_requests": self.intercepted_requests,
            "screenshot": self.screenshot_path,
        }


class PageStepMixin:
    """
    基于 Playwright Page 的通用步骤处理器（L1/L2/L3）。

    页面同构原则：web 的 tab 和 electron 的渲染进程都是 Page 对象，
    因此 click/fill/assert 等操作对两者完全通用。
    """

    # ──────────────────────────────────────────────
    # 事件监听（L1 + L2 的数据收集）
    # ──────────────────────────────────────────────

    def _on_console(self, msg):
        """收集控制台错误（L1）"""
        if msg.type == "error":
            self._console_errors.append({
                "text": msg.text,
                "location": f"{msg.location.get('url', '')}:{msg.location.get('lineNumber', '')}",
            })

    def _on_request(self, request):
        """收集 API 请求（L2）"""
        url = request.url
        base = (self.base_url or "").split("//")[-1].split("/")[0]
        if base and base in url and ("/api/" in url or "/admin.php" in url):
            self._intercepted.append({
                "url": url,
                "method": request.method,
                "post_data": request.post_data,
            })

    # ──────────────────────────────────────────────
    # 主入口：执行单条用例
    # ──────────────────────────────────────────────

    def execute_case(self, case) -> WebStepResult:
        """
        执行一条前端测试用例。

        case 支持两种格式：
          1. 单步：{"step": "navigate", "path": "/xxx"}
          2. 多步：{"steps": [{"action": "navigate", ...}, ...]}
        """
        t0 = time.perf_counter()
        steps = case.get("steps", [case])  # 无 steps 字段则把整个 case 当单步

        # 重置本轮数据
        self._console_errors = []
        self._intercepted = []

        all_passed = True
        all_errors = []
        failure_screenshot = None  # 失败时自动截图路径

        for step_def in steps:
            step_result = self._execute_step(step_def)
            if not step_result.passed:
                all_passed = False
                all_errors.append(step_result.error)
                # 失败时自动截图（仅第一次失败时截，避免重复）
                if failure_screenshot is None:
                    failure_screenshot = self._auto_screenshot()

        result = WebStepResult(
            step_name=case.get("name", case.get("id", "")),
            passed=all_passed,
            error="; ".join(all_errors) if all_errors else "",
            duration_ms=(time.perf_counter() - t0) * 1000,
            console_errors=self._console_errors,
            intercepted_requests=self._intercepted,
            screenshot_path=failure_screenshot,
        )
        return result

    # ──────────────────────────────────────────────
    # L3 操作分发
    # ──────────────────────────────────────────────

    def _step_handlers(self) -> dict:
        """步骤动词表。子类可 override 后 update 自有动词。"""
        return {
            "navigate":        self._nav,
            "click":           self._click_testid,
            "fill":            self._fill_testid,
            "assert_visible":  self._assert_visible,
            "assert_text":     self._assert_text,
            "press":           self._press,
            "screenshot":      self._screenshot,
            "wait_for":        self._wait_for,
            "select_option":   self._select_option,
            "evaluate":        self._evaluate,
            "check_console":   self._check_console_step,
        }

    def _execute_step(self, step_def: dict) -> WebStepResult:
        """执行单条操作步骤"""
        action = step_def.get("action", step_def.get("step", ""))
        t0 = time.perf_counter()

        handlers = self._step_handlers()

        handler = handlers.get(action)
        if not handler:
            return WebStepResult(
                action, False, error=f"未知操作: {action}。可用: {list(handlers.keys())}"
            )

        try:
            result = handler(step_def)
            result.step_name = action
            result.duration_ms = (time.perf_counter() - t0) * 1000
            return result
        except Exception as exc:
            return WebStepResult(action, False, error=str(exc), duration_ms=(time.perf_counter() - t0) * 1000)

    # ──────────────────────────────────────────────
    # L1: 页面健康检测
    # ──────────────────────────────────────────────

    def check_console_errors(self) -> WebStepResult:
        """检查页面是否有 JS 控制台错误（L1）"""
        errors = self._console_errors
        if errors:
            return WebStepResult(
                "check_console_errors", False,
                error=f"发现 {len(errors)} 个 JS 错误",
                console_errors=errors,
            )
        return WebStepResult("check_console_errors", True)

    def _check_console_step(self, step_def: dict) -> WebStepResult:
        """作为步骤动词的 check_console（重置后收集到的错误检查）"""
        return self.check_console_errors()

    # ──────────────────────────────────────────────
    # L2: API 拦截验证
    # ──────────────────────────────────────────────

    def verify_intercepted(self, intercept_rules: dict) -> WebStepResult:
        """
        验证拦截到的 API 请求是否符合预期（L2）。

        intercept_rules 格式：
        {
          "url_pattern": "/api/admin/customer-manage/list",
          "method": "POST",
          "assert_body": {"company_id": 2},
          "assert_headers": {"Content-Type": "application/json"}
        }
        """
        pattern = intercept_rules.get("url_pattern", "")
        expected_method = intercept_rules.get("method", "").upper()
        assert_body = intercept_rules.get("assert_body", {})

        # 找到匹配的请求
        matched = []
        for req in self._intercepted:
            if pattern and pattern not in req["url"]:
                continue
            if expected_method and req["method"].upper() != expected_method:
                continue
            matched.append(req)

        if not matched:
            return WebStepResult(
                "verify_intercepted", False,
                error=f"未拦截到匹配的请求 (pattern={pattern}, method={expected_method})",
            )

        # 取最后一个匹配的请求（通常是最终态）
        target = matched[-1]
        errors = []

        # 校验请求体
        if assert_body:
            import json
            try:
                actual_body = json.loads(target["post_data"] or "{}")
                for key, expected_val in assert_body.items():
                    actual_val = actual_body.get(key)
                    if str(actual_val) != str(expected_val):
                        errors.append(
                            f"body.{key}: 期望 {expected_val!r}, 实际 {actual_val!r}"
                        )
            except json.JSONDecodeError:
                errors.append(f"请求体无法解析为 JSON: {target['post_data'][:200]}")

        if errors:
            return WebStepResult(
                "verify_intercepted", False,
                error=f"API 拦截验证失败: {'; '.join(errors)}",
                intercepted_requests=matched,
            )

        return WebStepResult(
            "verify_intercepted", True,
            intercepted_requests=matched,
        )

    # ──────────────────────────────────────────────
    # L3: 基于 testid 的操作（不依赖 CSS/DOM 结构）
    # ──────────────────────────────────────────────

    def _click_testid(self, step_def: dict) -> WebStepResult:
        """点击元素（优先 testid，回退 CSS selector —— 桌面应用/Electron 场景常用）"""
        test_id = step_def.get("test_id", step_def.get("testid", ""))
        selector = step_def.get("selector", "")
        if test_id:
            locator = self._page.get_by_test_id(test_id)
        elif selector:
            locator = self._page.locator(selector)
        else:
            raise ValueError("click 操作需要 test_id 或 selector 参数")
        locator.click(timeout=step_def.get("timeout", 5000))
        return WebStepResult("click", True, actual=test_id or selector)

    def _fill_testid(self, step_def: dict) -> WebStepResult:
        """填写表单（优先 testid，回退 CSS selector）。contenteditable 用键盘输入（fill 不支持）。"""
        test_id = step_def.get("test_id", step_def.get("testid", ""))
        selector = step_def.get("selector", "")
        value = step_def.get("value", "")
        if not value:
            raise ValueError("fill 操作需要 value 参数")
        if test_id:
            locator = self._page.get_by_test_id(test_id)
        elif selector:
            locator = self._page.locator(selector)
        else:
            raise ValueError("fill 操作需要 test_id 或 selector 参数")
        try:
            locator.fill(value, timeout=step_def.get("timeout", 5000))
        except Exception:
            # contenteditable 元素 fill 会抛错 → 点击聚焦 + 键盘输入
            locator.click(timeout=step_def.get("timeout", 5000))
            self._page.keyboard.type(value, delay=30)
        return WebStepResult("fill", True, actual=f"{test_id or selector}={value}")

    def _assert_visible(self, step_def: dict) -> WebStepResult:
        """断言元素可见（优先 testid，回退 selector）"""
        test_id = step_def.get("test_id", step_def.get("testid", ""))
        selector = step_def.get("selector", "")
        timeout = step_def.get("timeout", 5000)

        if test_id:
            locator = self._page.get_by_test_id(test_id)
        elif selector:
            locator = self._page.locator(selector)
        else:
            raise ValueError("assert_visible 需要 test_id 或 selector")

        try:
            locator.wait_for(state="visible", timeout=timeout)
            return WebStepResult("assert_visible", True)
        except Exception:
            target = test_id or selector
            return WebStepResult("assert_visible", False, error=f"元素不可见: {target}")

    # ──────────────────────────────────────────────
    # 辅助操作
    # ──────────────────────────────────────────────

    def _nav(self, step_def: dict) -> WebStepResult:
        path = step_def.get("path", "/")
        url = self.base_url.rstrip("/") + "/" + path.lstrip("/")
        self._page.goto(url, wait_until="networkidle")
        return WebStepResult("navigate", True, actual=url)

    def _assert_text(self, step_def: dict) -> WebStepResult:
        text = step_def.get("text", "")
        selector = step_def.get("test_id", step_def.get("selector", ""))
        if selector:
            element = self._page.get_by_test_id(selector) if step_def.get("test_id") else self._page.locator(selector)
            actual = element.inner_text(timeout=step_def.get("timeout", 5000))
        else:
            actual = self._page.content()
        passed = text in actual
        return WebStepResult(
            "assert_text", passed,
            actual=actual[:200],
            error="" if passed else f"期望包含 '{text}', 实际不包含",
        )

    def _press(self, step_def: dict) -> WebStepResult:
        key = step_def.get("key", "")
        self._page.keyboard.press(key)
        return WebStepResult("press", True, actual=key)

    def _screenshot(self, step_def: dict) -> WebStepResult:
        import os
        path = step_def.get("path", f"C:/cache/screenshots/ss_{int(time.time())}.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._page.screenshot(path=path, full_page=step_def.get("full_page", False))
        return WebStepResult("screenshot", True, actual=path)

    def _auto_screenshot(self) -> str:
        """测试失败时自动截图，返回文件路径"""
        import os
        path = f"C:/cache/screenshots/fail_{int(time.time())}.png"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            self._page.screenshot(path=path, full_page=True)
            return path
        except Exception:
            return None

    def _wait_for(self, step_def: dict) -> WebStepResult:
        selector = step_def.get("test_id", step_def.get("selector", ""))
        state = step_def.get("state", "visible")
        timeout = step_def.get("timeout", 10000)

        # 无 selector → 只等待 timeout
        if not selector and not step_def.get("test_id"):
            self._page.wait_for_timeout(timeout)
            return WebStepResult("wait_for", True)

        if step_def.get("test_id"):
            self._page.get_by_test_id(selector).wait_for(state=state, timeout=timeout)
        else:
            self._page.wait_for_selector(selector, state=state, timeout=timeout)
        return WebStepResult("wait_for", True)

    def _select_option(self, step_def: dict) -> WebStepResult:
        selector = step_def.get("test_id", step_def.get("selector", ""))
        value = step_def.get("value", "")
        locator = self._page.get_by_test_id(selector) if step_def.get("test_id") else self._page.locator(selector)
        locator.select_option(value)
        return WebStepResult("select_option", True, actual=value)

    def _evaluate(self, step_def: dict) -> WebStepResult:
        script = step_def.get("script", "")
        # 智能包装：含 await 或任何位置 return 的脚本包成 async IIFE（支持顶层 await + 返回值），
        # 纯表达式则原样执行（Playwright 表达式语义）
        stripped = script.strip()
        has_await = "await " in script
        has_return = stripped.startswith("return ") or " return " in script or "\nreturn " in script
        if has_await or has_return:
            wrapped = f"(async () => {{ {script} }})()"
            result = self._page.evaluate(wrapped)
        else:
            result = self._page.evaluate(script)
        return WebStepResult("evaluate", True, actual=str(result)[:200])

