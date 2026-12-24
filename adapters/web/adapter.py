"""
GTest Playwright 前端适配器 — 三层测试策略

L1 页面健康检测：打开页面，检查 JS 控制台有无错误
L2 API 拦截验证：验证前端是否正确调用后端接口
L3 testid 功能测试：通过 data-testid 做用户流程验证

步骤处理器已抽取到 steps.py（PageStepMixin），
本文件只负责：浏览器生命周期管理 + 页面事件挂载。
"""

import logging
from .steps import PageStepMixin, WebStepResult  # noqa: F401 — WebStepResult 供外部 import 兼容

logger = logging.getLogger("gtest.web")


class PlaywrightAdapter(PageStepMixin):
    """
    Playwright 前端适配器 — 三层测试策略。

    不继承 BaseAdapter（前端测试不是 HTTP 请求模式），
    但实现兼容的接口，供套件执行器调用。

    步骤处理器（click/fill/assert_* 等）全部来自 PageStepMixin，
    与 electron 适配器共享同一套渲染层操作。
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
