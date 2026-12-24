"""
RMP 适配器 — 对接 rmp-api 本地接口

登录机制：POST /api/admin/login → 返回 access_token → 后续请求 Authorization header
请求格式：GET 走 query params，POST/PUT/DELETE 走 JSON body
文件上传：multipart/form-data
"""

import os
import json
import logging
import requests
from typing import Optional

from adapters.base import BaseAdapter, Session, FixtureRecord
from adapters.rmp.factories import FACTORIES
from core.http_utils import parse_response
from core.env import load_env, env_or_none

logger = logging.getLogger("gtest.rmp")


# 分区 → base_url 映射
PARTITION_URLS = {
    "main": "http://rmp-api.me/admin.php",
    "a":    "http://rmp-api-a.me/admin.php",
    "b":    "http://rmp-api-b.me/admin.php",
    "c":    "http://rmp-api-c.me/admin.php",
    "d":    "http://rmp-api-d.me/admin.php",
}

# 环境 → 密码环境变量名（值从 .env / 系统环境变量读，不入代码）
RMP_PASSWORD_ENV_KEYS = {
    "dev":  "GTEST_RMP_PASSWORD_DEV",
    "test": "GTEST_RMP_PASSWORD_TEST",
    "gray": "GTEST_RMP_PASSWORD_GRAY",
    "prod": "GTEST_RMP_PASSWORD_PROD",
}


class RmpAdapter(BaseAdapter):
    """RMP 后端接口适配器 — 支持多账号切换"""

    name = "rmp"

    def __init__(self, config: dict):
        super().__init__(config)
        load_env()

        # 如果未显式指定 base_url，则按分区推导
        partition = config.get("partition", "a")
        self.base_url = config.get("base_url") or PARTITION_URLS.get(partition, PARTITION_URLS["a"])

        self.default_account = config.get("account", "ca-admin")
        self.env = config.get("env", "dev")
        self.default_password = (
            config.get("password")
            or env_or_none(RMP_PASSWORD_ENV_KEYS.get(self.env, ""), "GTEST_RMP_PASSWORD")
            or self._fail_fast_missing_password()
        )

        # 账号级密码映射（account → password），优先级高于环境级密码
        self.account_passwords: dict[str, str] = config.get("accounts", {})

        # 自动加载 GTest 内置测试账号配置
        self._load_builtin_accounts()

        # 多账号 session 缓存（account → Session）
        self._session_cache: dict[str, Session] = {}

        # 内部 requests.Session 复用连接
        self._http = requests.Session()
        self._http.verify = False

    # ──────────────────────────────────────────────
    # 内置测试账号自动加载
    # ──────────────────────────────────────────────

    def _fail_fast_missing_password(self) -> str:
        """密码未配置时立即报错（绝不静默兜底错误密码）"""
        env_key = RMP_PASSWORD_ENV_KEYS.get(self.env, "GTEST_RMP_PASSWORD")
        raise RuntimeError(
            f"RMP 环境 '{self.env}' 密码未配置："
            f"请在 .env 或系统环境变量中设置 {env_key}（模板见 .env.example），"
            f"或在套件 adapter_config 中显式传 password"
        )

    def _load_builtin_accounts(self):
        """从 config/test_accounts.json 加载内置测试账号密码。

        优先级：用例级 accounts > 内置 test_accounts.json > 环境级默认密码
        """
        import os
        # __file__ = GTest/adapters/rmp/adapter.py
        # 需要回到 GTest/ 目录
        gtest_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        builtin_path = os.path.join(gtest_root, "config", "test_accounts.json")
        if not os.path.exists(builtin_path):
            logger.debug(f"内置账号配置不存在: {builtin_path}")
            return

        with open(builtin_path, "r", encoding="utf-8") as f:
            builtin = json.load(f)

        env_accounts = builtin.get(self.env, {})
        for account, info in env_accounts.items():
            # 不覆盖用例级已配置的密码
            if account not in self.account_passwords:
                self.account_passwords[account] = info["password"]

    # ──────────────────────────────────────────────
    # 登录与会话 — 多账号支持
    # ──────────────────────────────────────────────

    def login(self) -> Session:
        """BaseAdapter 接口适配 — 登录默认账号"""
        return self.get_session()

    def get_session(self, account: str = None) -> Session:
        """获取已登录的会话（多账号缓存）。

        :param account: 账号名（空或 None = 用默认账号）
        """
        target = account or self.default_account

        # 缓存命中
        if target in self._session_cache:
            return self._session_cache[target]

        # 缓存未命中 → 登录
        session = self._login(target)
        self._session_cache[target] = session
        return session

    def _login(self, account: str) -> Session:
        """用指定账号登录，返回 Session。

        密码优先级：账号级密码(account_passwords) > 环境级默认密码(default_password)
        """
        password = self.account_passwords.get(account, self.default_password)

        login_url = self.base_url + "/api/admin/login"
        login_data = {
            "account": account,
            "password": password,
            "identity_type": 0,
            "is_pc_login": 1,
            "RSApassword": 0,
            "fingerprint": f"gtest_{account}",
        }

        logger.debug(f"RMP 登录: {login_url} (account={account})")
        resp = self._http.post(
            login_url,
            json=login_data,
            headers={"Content-Type": "application/json", "x-request-source": "pc"},
            timeout=30,
        )

        parsed = parse_response(resp)
        if not parsed["ok"]:
            err = parsed.get("error", {})
            raise RuntimeError(
                f"RMP 登录失败(account={account}): HTTP {resp.status_code}, "
                f"{'HTML 错误页' if parsed.get('is_html_error') else '非 JSON 响应'}, "
                f"code={err.get('code', 0)}, message={err.get('message', '')}"
            )

        body = parsed["json"]
        token = body.get("data", {}).get("access_token", "")
        if not token:
            raise RuntimeError(f"RMP 登录失败(account={account}): {body}")

        logger.debug(f"RMP 登录成功: {account} (token={token[:16]}...)")

        return Session(
            adapter_name=self.name,
            base_url=self.base_url,
            headers={
                "Authorization": token,
                "x-request-source": "pc",
            },
            raw=self._http,
        )

    def switch_account(self, account: str) -> None:
        """强制切换账号（清缓存并重新登录）"""
        if account in self._session_cache:
            del self._session_cache[account]
        self.get_session(account)

    # ──────────────────────────────────────────────
    # 请求发送
    # ──────────────────────────────────────────────

    def send_request(
        self,
        url: str,
        method: str = "GET",
        params: dict = None,
        headers: dict = None,
        files: dict = None,
        account: str = None,
    ) -> requests.Response:
        """发送 HTTP 请求，自动注入 Authorization（支持多账号）"""
        session = self.get_session(account)
        full_url = self.base_url + url
        method = method.upper()

        # 合并 headers：会话 headers + 用例自定义 headers
        merged_headers = dict(session.headers)
        if headers:
            merged_headers.update(headers)

        if files:
            # 文件上传：multipart/form-data（不能设 Content-Type，让 requests 自动生成 boundary）
            form_data = {k: str(v) for k, v in (params or {}).items()}
            opened_files = {}
            try:
                for field_name, file_path in files.items():
                    file_path = os.path.abspath(str(file_path))
                    if not os.path.isfile(file_path):
                        raise FileNotFoundError(f"文件不存在: {file_path}")
                    opened_files[field_name] = (os.path.basename(file_path), open(file_path, "rb"))
                resp = self._http.post(
                    full_url, data=form_data, files=opened_files,
                    headers=merged_headers, timeout=60,
                )
            finally:
                for _, (_, f) in opened_files.items():
                    f.close()
        else:
            merged_headers["Content-Type"] = "application/json"
            if method == "GET":
                resp = self._http.get(full_url, params=params, headers=merged_headers, timeout=120)
            elif method == "POST":
                resp = self._http.post(full_url, json=params, headers=merged_headers, timeout=120)
            elif method == "PUT":
                resp = self._http.put(full_url, json=params, headers=merged_headers, timeout=120)
            elif method == "DELETE":
                resp = self._http.delete(full_url, params=params, headers=merged_headers, timeout=120)
            else:
                raise ValueError(f"不支持的 HTTP 方法: {method}")

        return resp

    # ──────────────────────────────────────────────
    # 夹具（数据工厂）
    # ──────────────────────────────────────────────

    def create_fixture(self, fixture_name: str) -> FixtureRecord:
        """按夹具名调用对应的工厂方法创建数据"""
        if fixture_name not in FACTORIES:
            raise ValueError(
                f"RMP 适配器无 '{fixture_name}' 工厂。"
                f"可用: {list(FACTORIES.keys())}"
            )

        factory_fn = FACTORIES[fixture_name]
        return factory_fn(self)

    def destroy_fixture(self, record: FixtureRecord):
        """按 entity_type + entity_id 调用对应的清理方法"""
        destroy_fn_name = f"_destroy_{record.entity_type}"
        destroy_fn = getattr(self, destroy_fn_name, None)
        if destroy_fn is None:
            logger.warning(f"RMP 适配器无 '{record.entity_type}' 清理方法，跳过")
            return
        destroy_fn(record)

    # ──────────────────────────────────────────────
    # 内置清理方法（entity_type 对应）
    # ──────────────────────────────────────────────

    def _destroy_customer(self, record: FixtureRecord):
        """清理：软删除客户（通过接口）"""
        self.send_request(
            url=f"/api/admin/customer-manage/del/{record.entity_id}",
            method="DELETE",
        )

    def _destroy_dept(self, record: FixtureRecord):
        """清理：删除部门"""
        self.send_request(
            url="/api/admin/department-manage/delete",
            method="DELETE",
            params={"department_id": record.entity_id},
        )

    def _destroy_work_station(self, record: FixtureRecord):
        """清理：删除工位"""
        self.send_request(
            url=f"/api/admin/work-station/del/{record.entity_id}",
            method="DELETE",
        )
