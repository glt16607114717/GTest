"""
AI-OS 适配器 — 对接 AI-OS Go 后端

登录机制：POST /api/login → 返回 token → 后续请求 Authorization header
"""

import logging
import requests

from adapters.base import BaseAdapter, Session, FixtureRecord
from core.http_utils import parse_response

logger = logging.getLogger("gtest.aios")


class AiosAdapter(BaseAdapter):
    """AI-OS 后端接口适配器"""

    name = "aios"

    def __init__(self, config: dict):
        super().__init__(config)
        self.base_url = config.get("base_url", "http://8.163.127.182:18731")
        self.username = config.get("account", "桂良涛")
        self.password = config.get("password", "***REMOVED***")

        self._http = requests.Session()
        self._http.verify = False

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
