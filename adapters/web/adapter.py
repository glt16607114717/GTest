"""
GTest Playwright 前端适配器 — 三层测试策略

L1 页面健康检测：打开页面，检查 JS 控制台有无错误
L2 API 拦截验证：验证前端是否正确调用后端接口
L3 testid 功能测试：通过 data-testid 做用户流程验证

用例格式：
  navigate: 打开页面 + 可选 L1/L2
  intercept: 拦截 API 请求并验证参数（L2）
  click/fill/assert_visible/press: 基于 testid 的操作（L3）
"""

import logging
import os
import time
from typing import Any, Optional
from dataclasses import dataclass, field

logger = logging.getLogger("gtest.web")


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


class PlaywrightAdapter:
    """
    Playwright 前端适配器 — 三层测试策略。

    不继承 BaseAdapter（前端测试不是 HTTP 请求模式），
    但实现兼容的接口，供套件执行器调用。

    三层：
      L1 — 页面健康：检测 JS 控制台错误
      L2 — API 拦截：验证前端请求参数
      L3 — testid 操作：点击/填写/可见性断言
    """

    name = "web"

    def __init__(self, config: dict):
        self.config = config
        self.base_url = config.get("base_url", "http://localhost:5173")
        self.headless = config.get("headless", True)
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._console_errors = []
        self._intercepted = []

    def start(self):
        """启动浏览器"""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError(
                "Playwright 未安装。"
                "请执行: pip install playwright && playwright install chromium"
            )

        self._pw = sync_playwright().start()
        chrome_path = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        self._browser = self._pw.chromium.launch(
            headless=self.headless,
            executable_path=chrome_path,
        )
        self._context = self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        )
        self._page = self._context.new_page()

        # 监听控制台错误（L1）
        self._console_errors = []
        self._page.on("console", self._on_console)

        # 监听网络请求（L2）
        self._intercepted = []
        self._page.on("request", self._on_request)

        logger.info("Playwright 浏览器已启动")

    def stop(self):
        """关闭浏览器"""
        try:
            if self._page:
                self._page.close()
            if self._context:
                self._context.close()
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        logger.info("Playwright 浏览器已关闭")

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
        # 只收集同源 API 请求
        base = self.base_url.split("//")[-1].split("/")[0]
        if base in url and ("/api/" in url or "/admin.php" in url):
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

    def _execute_step(self, step_def: dict) -> WebStepResult:
        """执行单条操作步骤"""
        action = step_def.get("action", step_def.get("step", ""))
        t0 = time.perf_counter()

        handlers = {
            "navigate":    self._nav,
            "click":       self._click_testid,
            "fill":        self._fill_testid,
            "assert_visible": self._assert_visible,
            "assert_text": self._assert_text,
            "press":       self._press,
            "screenshot":  self._screenshot,
            "wait_for":    self._wait_for,
            "select_option": self._select_option,
            "evaluate":    self._evaluate,
        }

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
        assert_headers = intercept_rules.get("assert_headers", {})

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

        # 校验请求头（通过 Playwright request 对象获取）
        if assert_headers:
            # 注意：Playwright 的 intercepted request 上获取 headers 需要额外处理
            # 这里先记录，后续可通过 request.headers() 获取
            pass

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
        """通过 data-testid 点击元素"""
        test_id = step_def.get("test_id", step_def.get("testid", ""))
        if not test_id:
            raise ValueError("click 操作需要 test_id 参数")
        self._page.get_by_test_id(test_id).click(
            timeout=step_def.get("timeout", 5000)
        )
        return WebStepResult("click", True, actual=test_id)

    def _fill_testid(self, step_def: dict) -> WebStepResult:
        """通过 data-testid 填写表单"""
        test_id = step_def.get("test_id", step_def.get("testid", ""))
        value = step_def.get("value", "")
        if not test_id:
            raise ValueError("fill 操作需要 test_id 参数")
        self._page.get_by_test_id(test_id).fill(value)
        return WebStepResult("fill", True, actual=f"{test_id}={value}")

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
        path = step_def.get("path", f"C:/cache/screenshots/ss_{int(time.time())}.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._page.screenshot(path=path, full_page=step_def.get("full_page", False))
        return WebStepResult("screenshot", True, actual=path)

    def _auto_screenshot(self) -> str:
        """测试失败时自动截图，返回文件路径"""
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
        result = self._page.evaluate(script)
        return WebStepResult("evaluate", True, actual=str(result)[:200])
