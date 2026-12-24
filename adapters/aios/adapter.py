"""
AI-OS 适配器 — 对接 AI-OS Go 后端

登录机制：POST /api/login → 返回 token → 后续请求 Authorization header
"""

import logging
import requests

from adapters.base import BaseAdapter, Session, FixtureRecord
from core.http_utils import parse_response
from core.env import load_env, env_or_none

logger = logging.getLogger("gtest.aios")


class AiosAdapter(BaseAdapter):
    """AI-OS 后端接口适配器"""

    name = "aios"

    def __init__(self, config: dict):
        super().__init__(config)
        load_env()

        # 连接三要素一律外部配置：套件 adapter_config > 环境变量 > 报错
        self.base_url = (
            config.get("base_url")
            or env_or_none("GTEST_AIOS_BASE_URL")
            or self._missing("base_url", "GTEST_AIOS_BASE_URL")
        )
        self.username = (
            config.get("account")
            or env_or_none("GTEST_AIOS_ACCOUNT")
            or self._missing("account", "GTEST_AIOS_ACCOUNT")
        )
        self.password = (
            config.get("password")
            or env_or_none("GTEST_AIOS_PASSWORD")
            or self._missing("password", "GTEST_AIOS_PASSWORD")
        )

        self._http = requests.Session()
        self._http.verify = False

    @staticmethod
    def _missing(field: str, env_key: str) -> str:
        """必填项缺失时立即报错（不做静默兜底）"""
        raise RuntimeError(
            f"AI-OS {field} 未配置：请在 .env 或系统环境变量中设置 {env_key}"
            f"（模板见 .env.example），或在套件 adapter_config 中显式传 {field}"
        )

    def login(self) -> Session:
        """AI-OS 登录"""
        login_url = f"{self.base_url}/api/login"
        logger.debug(f"AI-OS 登录: {login_url}")

        resp = self._http.post(
            login_url,
            json={"username": self.username, "password": self.password},
            headers={"Content-Type": "application/json"},
            timeout=30,
        )

        parsed = parse_response(resp)
        if not parsed["ok"]:
            err = parsed.get("error", {})
            raise RuntimeError(
                f"AI-OS 登录失败: HTTP {resp.status_code}, "
                f"{'HTML 错误页' if parsed.get('is_html_error') else '非 JSON 响应'}, "
                f"code={err.get('code', 0)}, message={err.get('message', '')}"
            )

        body = parsed["json"]

        if not body.get("ok") or not body.get("data", {}).get("token"):
            raise RuntimeError(f"AI-OS 登录失败: {body}")

        token = body["data"]["token"]
        logger.debug(f"AI-OS 登录成功, token={token[:16]}...")

        return Session(
            adapter_name=self.name,
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}"},
            raw=self._http,
        )

    def send_request(
        self,
        url: str,
        method: str = "GET",
        params: dict = None,
        headers: dict = None,
        files: dict = None,
    ) -> requests.Response:
        session = self.get_session()
        full_url = self.base_url + url
        method = method.upper()

        merged_headers = dict(session.headers)
        if headers:
            merged_headers.update(headers)

        if method == "GET":
            return self._http.get(full_url, params=params, headers=merged_headers, timeout=60)
        elif method == "POST":
            if files:
                opened = {}
                try:
                    for k, v in files.items():
                        f = open(str(v), "rb")
                        opened[k] = (v, f)
                    return self._http.post(full_url, data=params or {}, files=opened,
                                          headers=merged_headers, timeout=60)
                finally:
                    for _, f in opened.values():
                        f.close()
            return self._http.post(full_url, json=params, headers=merged_headers, timeout=60)
        elif method == "PUT":
            return self._http.put(full_url, json=params, headers=merged_headers, timeout=60)
        elif method == "DELETE":
            return self._http.delete(full_url, params=params, headers=merged_headers, timeout=60)
        else:
            raise ValueError(f"不支持的 HTTP 方法: {method}")

    def create_fixture(self, fixture_name: str) -> FixtureRecord:
        raise NotImplementedError(f"AI-OS 适配器暂无 '{fixture_name}' 工厂")

    def destroy_fixture(self, record: FixtureRecord):
        pass
