"""
Electron 适配器 — GTest 桌面应用测试（GCode 专用起点，可扩展到任意 Electron 应用）

核心机制（CDP 附加模式）:
  为什么不用 pw.electron.launch？— Python Playwright 没有实现 electron 属性（JS 版独有）。
  改用 Chrome DevTools Protocol 附加：
    1. 用 --remote-debugging-port=0 启动被测 exe（subprocess）
    2. 读 stderr 拿到实际分配的端口（DevTools listening on 127.0.0.1:XXXX）
    3. pw.chromium.connect_over_cdp("http://127.0.0.1:XXXX") 附加
    4. 得到标准 Page 对象 → PageStepMixin 的全部 L1/L2/L3 操作可用
  主进程验证：渲染层 page.evaluate("window.electronAPI.xxx()") 走 preload 桥调 IPC。

双模式（suite 配置 executable 字段切换）:
  1. 打包版: "executable": "C:/cache/gcode-test-build/win-unpacked/GCode Test.exe"
     — 最接近真实用户（NSIS 安装包解包产物）
  2. 开发版: "executable": "E:/wwwroot/GCode/node_modules/electron/dist/electron.exe"
             "args": ["E:/wwwroot/GCode"]
     — 快速迭代（改完代码直接跑，不用打包）

依赖宿主: PageStepMixin（渲染进程操作与 web 适配器完全同构）
"""

import json
import logging
import os
import re
import socket
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adapters.web.steps import PageStepMixin, WebStepResult  # noqa: E402

logger = logging.getLogger("gtest.electron")

# CDP 附加等待 stderr 出现 DevTools 监听行的超时
DEVTOOLS_WAIT_TIMEOUT = 20_000  # ms
# 应用启动后等窗口的兜底轮询间隔
POLL_INTERVAL = 0.3  # s


def _find_free_port() -> int:
    """让 OS 分配一个空闲端口（避免写死端口冲突）"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ElectronAdapter(PageStepMixin):
    """Electron 桌面应用适配器（CDP 附加模式）"""

    def __init__(self, config: dict):
        self.config = config
        self.executable = config.get("executable", "")
        self.app_args = list(config.get("args", []))
        self.app_name = config.get("app_name", "Electron App")

        # PageStepMixin 约定的属性
        self._page = None
        self._console_errors = []
        self._intercepted = []
        self.base_url = ""

        # CDP 会话
        self._pw = None
        self._browser = None
        self._proc = None      # 被测应用子进程
        self._cdp_port = None

    # ──────────────────────────────────────────────
    # 生命周期
    # ──────────────────────────────────────────────

    def setup(self):
        """启动被测 Electron 应用并 CDP 附加"""
        # attach 模式：连已运行的实例（如 npm run dev 的 HMR 开发版），不启动不接管
        attach_url = self.config.get("attach_cdp_url", "")
        if attach_url:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.connect_over_cdp(attach_url)
            self._page = self._wait_for_target_page()
            self._page.on("console", self._on_console)
            self._page.on("request", self._on_request)
            logger.info("[attach] 已附加运行中的应用: %s（测完不杀进程）", self._page.url)
            return

        if not self.executable:
            raise ValueError(
                "suite 需要 'executable' 字段指向被测应用的 exe\n"
                "  打包版: C:/cache/gcode-test-build/win-unpacked/GCode Test.exe\n"
                "  开发版: node_modules/electron/dist/electron.exe + args:[项目根]\n"
                "  attach: attach_cdp_url 指向已运行实例的 CDP 端口（HMR 常驻开发）"
            )
        if not os.path.exists(self.executable):
            raise FileNotFoundError(f"被测应用不存在: {self.executable}")

        self._cdp_port = _find_free_port()
        cmd = [self.executable] + self.app_args + [f"--remote-debugging-port={self._cdp_port}"]

        logger.info("启动 Electron 应用: %s", " ".join(cmd))
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            # Windows: 避免测试框架退出时带走应用（应用独立存活）
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS,
        )

        self._pw = sync_playwright().start()
        self._browser = self._wait_devtools_and_connect()
        self._page = self._wait_for_target_page()

        # 挂 L1/L2 监听（与 web 适配器同构）
        self._page.on("console", self._on_console)
        self._page.on("request", self._on_request)

        logger.info("渲染进程就绪: %s", self._page.url)

    def _wait_devtools_and_connect(self):
        """轮询 CDP 端口直到 DevTools 就绪，然后附加。

        不解析 stderr（DETACHED 模式下管道读不到），
        直接轮询 http://127.0.0.1:port/json/version 是否可访问。
        """
        import urllib.request

        deadline = time.time() + DEVTOOLS_WAIT_TIMEOUT / 1000
        url = f"http://127.0.0.1:{self._cdp_port}/json/version"
        while time.time() < deadline:
            # 应用进程死了要立刻发现（不能傻等超时）
            if self._proc.poll() is not None:
                raise RuntimeError(
                    f"被测应用启动即退出（exit={self._proc.returncode}），"
                    f"检查 exe 是否损坏/被单实例锁拒绝: {self.executable}"
                )
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    if resp.status == 200:
                        ver = json.loads(resp.read().decode())
                        logger.info("DevTools 就绪: Electron %s / Chrome %s",
                                    ver.get("Node"), ver.get("Browser"))
                        return self._pw.chromium.connect_over_cdp(
                            f"http://127.0.0.1:{self._cdp_port}"
                        )
            except Exception:
                time.sleep(POLL_INTERVAL)

        raise TimeoutError(
            f"等待 DevTools 端口超时（{DEVTOOLS_WAIT_TIMEOUT}ms）。"
            f"应用可能没有响应 --remote-debugging-port。端口: {self._cdp_port}"
        )

    def _wait_for_main_page(self):
        """等待主窗口页面出现（应用启动需要时间）"""
        deadline = time.time() + 15
        while time.time() < deadline:
            for ctx in self._browser.contexts:
                for page in ctx.pages:
                    # 跳过 about:blank 等空页，找真实应用页
                    if page.url.startswith(("app://", "http://localhost", "file://", "http://127")):
                        return page
            time.sleep(POLL_INTERVAL)

        # 兜底：超时后如果有任何 page 就用第一个
        for ctx in self._browser.contexts:
            if ctx.pages:
                return ctx.pages[0]
        raise TimeoutError("等待主窗口页面超时（15s）——应用可能没有创建窗口")

    def _wait_for_target_page(self):
        """等待目标窗口页面出现。

        suite 配置 window_filter（URL 子串，如 "editor.html"）时，
        轮询所有 context 的 page，URL 含该子串即为目标（副窗口）。
        未配置时退化为 _wait_for_main_page 行为（第一个应用页）。
        """
        wf = self.config.get("window_filter", "")
        if not wf:
            return self._wait_for_main_page()
        deadline = time.time() + 20
        while time.time() < deadline:
            for ctx in self._browser.contexts:
                for page in ctx.pages:
                    if wf in page.url:
                        logger.info("命中目标窗口（filter=%s）: %s", wf, page.url)
                        return page
            time.sleep(POLL_INTERVAL)
        # 超时不 fail：window_filter 指向的窗口可能是套件执行中才创建的（如副窗口），
        # 降级到第一个页面（主窗口），后续步骤用 switch_window 动词切换
        fallback = None
        for ctx in self._browser.contexts:
            if ctx.pages:
                fallback = ctx.pages[0]
                break
        if fallback is not None:
            logger.warning(
                "目标窗口（filter=%s）20s 未出现，降级到首个页面（套件内可用 switch_window 切换）: %s",
                wf, fallback.url,
            )
            return fallback
        raise TimeoutError(
            f"等待目标窗口超时（20s）：window_filter={wf} 未匹配任何页面，且无任何可用页面"
        )

    def teardown(self):
        """关闭应用（套件执行后调用）。

        attach 模式只断开 CDP 连接，绝不杀应用进程——
        被附加的是开发者的 HMR 常驻实例（npm run dev），杀了会毁掉开发现场。
        """
        attached = bool(self.config.get("attach_cdp_url", ""))
        try:
            if self._browser:
                self._browser.close()
        except Exception as e:
            logger.warning("关闭 CDP 连接异常（忽略）: %s", e)
        if attached:
            logger.info("[attach] 已断开 CDP 连接（应用进程保留存活）")
            if self._pw:
                self._pw.stop()
            return
        try:
            if self._proc:
                self._proc.terminate()  # DETACHED 进程 terminate 在 Windows = TerminateProcess
        except Exception as e:
            logger.warning("关闭被测应用异常（忽略）: %s", e)
        finally:
            if self._pw:
                self._pw.stop()

    # ──────────────────────────────────────────────
    # Electron 特有步骤动词（在 Mixin 基础上扩展）
    # ──────────────────────────────────────────────

    def _step_handlers(self) -> dict:
        handlers = super()._step_handlers()
        handlers.update({
            "app_info":        self._app_info,
            "ipc_call":        self._ipc_call,
            "wait_for_window": self._wait_for_window,
            "switch_window":   self._switch_window,
        })
        return handlers

    def _switch_window(self, step_def: dict) -> WebStepResult:
        """切换 CDP 目标窗口（多窗口应用：主窗口 index.html / 副窗口 editor.html）

        url_contains: URL 子串匹配（如 "editor.html"）
        """
        needle = step_def.get("url_contains", "")
        if not needle:
            return WebStepResult("switch_window", False, error="switch_window 需要 url_contains 字段")
        deadline = time.time() + 15
        while time.time() < deadline:
            for ctx in self._browser.contexts:
                for page in ctx.pages:
                    if needle in page.url:
                        self._page = page
                        # 重挂 console/request 监听到新窗口
                        self._page.on("console", self._on_console)
                        self._page.on("request", self._on_request)
                        return WebStepResult("switch_window", True, actual=f"已切换窗口: {page.url}")
            time.sleep(POLL_INTERVAL)
        pages = [p.url for ctx in self._browser.contexts for p in ctx.pages]
        return WebStepResult("switch_window", False, error=f"未找到含 '{needle}' 的窗口（15s）。现有: {pages}")

    def _app_info(self, step_def: dict) -> WebStepResult:
        """应用信息：名称/版本（渲染层走 preload 桥调主进程 IPC）"""
        info = self._page.evaluate(
            "async () => ({"
            "  version: await window.electronAPI.updaterGetCurrentVersion(),"
            "})"
        )
        logger.info("app_info: %s", info)
        return WebStepResult("app_info", True, actual=json.dumps(info, ensure_ascii=False))

    def _ipc_call(self, step_def: dict) -> WebStepResult:
        """调用 preload 暴露的 IPC API（主进程能力探测）

        用法: {"action": "ipc_call", "method": "pathExists", "args": ["C:/Windows"]}
        """
        method = step_def.get("method", "")
        args = step_def.get("args", [])
        if not method:
            raise ValueError("ipc_call 需要 method 参数（electronAPI 上的方法名）")
        result = self._page.evaluate(
            "async ([m, a]) => {"
            "  const fn = window.electronAPI[m];"
            "  if (typeof fn !== 'function') throw new Error(`electronAPI.${m} 不存在`);"
            "  return await fn(...a);"
            "}",
            [method, args],
        )
        return WebStepResult("ipc_call", True, actual=str(result)[:500])

    def _wait_for_window(self, step_def: dict) -> WebStepResult:
        """等待新窗口出现（多窗口场景，如 设置/关于 弹窗）"""
        count = step_def.get("count", 2)
        timeout = step_def.get("timeout", 10000)

        def page_count() -> int:
            return sum(len(ctx.pages) for ctx in self._browser.contexts)

        start = time.time()
        while time.time() - start < timeout / 1000:
            if page_count() >= count:
                return WebStepResult("wait_for_window", True, actual=f"{page_count()} windows")
            time.sleep(POLL_INTERVAL)

        return WebStepResult(
            "wait_for_window", False,
            error=f"等待 {count} 个窗口超时（{timeout}ms），当前 {page_count()} 个",
        )
