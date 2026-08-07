"""
GTest HTTP 通用适配器

对应 api-debug 的 http 模式：纯客户端请求，不登录。
支持 GET/POST/PUT/DELETE + 自定义 headers。

用例格式：
  {
    "id": "H01",
    "name": "httpbin GET 测试",
    "url": "https://httpbin.org/get",
    "method": "GET",
    "params": {"key": "value"},
    "headers": {"X-Custom": "test"}
  }
"""

import logging
import requests
from typing import Optional

from adapters.base import BaseAdapter, Session, FixtureRecord

logger = logging.getLogger("gtest.http")


class HttpAdapter(BaseAdapter):
    """
    HTTP 通用适配器。

    不登录，不做业务逻辑，纯 HTTP 客户端。
    对应 api-debug 的 http 模式。
    """

    name = "http"

    def __init__(self, config: dict):
        super().__init__(config)
        self.base_url = config.get("base_url", "")

    def login(self) -> Session:
        """HTTP 模式不登录，直接返回空会话"""
        return Session(
            adapter_name=self.name,
            base_url=self.base_url,
        )

    def send_request(
        self,
        url: str,
        method: str = "GET",
        params: dict = None,
        headers: dict = None,
        files: dict = None,
    ) -> requests.Response:
        """
        发送 HTTP 请求。

        - url 如果是完整 URL（以 http 开头）直接用，否则拼接 base_url
        - GET 用 query string，其余用 JSON body
        - 支持文件上传（multipart/form-data）
        """
        # URL 拼接
        if url.startswith("http://") or url.startswith("https://"):
            full_url = url
        elif self.base_url:
            full_url = self.base_url.rstrip("/") + "/" + url.lstrip("/")
        else:
            full_url = url

        method = method.upper()
        default_headers = {"Content-Type": "application/json"}
        if headers:
            default_headers.update(headers)

        logger.debug(f"HTTP {method} {full_url}")

        if method == "GET":
            return requests.get(
                full_url, params=params, headers=default_headers,
                verify=False, timeout=120,
            )
        elif method == "POST":
            if files:
                # 文件上传：不用 json=，改用 data= + files=
                # Content-Type 让 requests 自动生成 boundary
                upload_headers = {k: v for k, v in default_headers.items()
                                  if k.lower() != "content-type"}
                form_data = {k: str(v) for k, v in (params or {}).items()}
                opened_files = []
                try:
                    import os
                    files_multi = {}
                    for field_name, file_path in files.items():
                        file_path = os.path.abspath(file_path)
                        if not os.path.isfile(file_path):
                            raise FileNotFoundError(f"文件不存在: {file_path}")
                        f = open(file_path, "rb")
                        opened_files.append(f)
                        files_multi[field_name] = (os.path.basename(file_path), f)
                    return requests.post(
                        full_url, data=form_data, files=files_multi,
                        headers=upload_headers, verify=False, timeout=60,
                    )
                finally:
                    for f in opened_files:
                        f.close()
            return requests.post(
                full_url, json=params, headers=default_headers,
                verify=False, timeout=120,
            )
        elif method == "PUT":
            return requests.put(
                full_url, json=params, headers=default_headers,
                verify=False, timeout=120,
            )
        elif method == "DELETE":
            return requests.delete(
                full_url, params=params, headers=default_headers,
                verify=False, timeout=120,
            )
        else:
            raise ValueError(f"不支持的 HTTP 方法: {method}")
