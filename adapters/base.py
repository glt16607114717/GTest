"""
gtest 适配器基类 — 业务适配层的接口契约

引擎层只认这个接口，不关心是 RMP 还是 AI-OS。

适配器职责：
  1. login()          — 登录目标系统，返回会话（cookie/token/headers）
  2. send_request()   — 用会话发送 HTTP 请求
  3. create_fixture() — 按夹具名创建测试数据（业务专属）
  4. destroy_fixture()— 按夹具名清理测试数据（业务专属）

引擎层（runner/suite）只调用这 4 个方法，业务逻辑全部封在适配器里。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional
import requests


@dataclass
class Session:
    """登录后的会话信息，跨用例复用"""
    adapter_name: str                           # 适配器名称（"rmp" / "aios"）
    cookies: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)
    base_url: str = ""                          # 基础地址
    raw: Any = None                             # 原始会话对象（如 requests.Session）


@dataclass
class FixtureRecord:
    """夹具创建后的记录，用于 teardown 时清理"""
    name: str                                   # 夹具名（如 "test_customer"）
    entity_type: str                            # 实体类型（如 "customer"）
    entity_id: Any                              # 实体 ID
    extra: dict = field(default_factory=dict)   # 清理时需要的额外信息


class BaseAdapter(ABC):
    """
    业务适配器抽象基类

    子类必须实现：login / send_request / create_fixture / destroy_fixture
    """

    name: str = "base"                          # 适配器名，子类覆盖

    def __init__(self, config: dict):
        """
        :param config: 适配器配置（从 suite 文件的 adapter.config 传入）
            常见字段：base_url, account, password, env 等
        """
        self.config = config
        self.base_url = config.get("base_url", "")
        self._session: Optional[Session] = None

    # ──────────────────────────────────────────────
    # 登录与会话
    # ──────────────────────────────────────────────

    @abstractmethod
    def login(self) -> Session:
        """
        登录目标系统，返回 Session。

        子类实现要点：
          - 发送登录请求
          - 提取 cookie/token
          - 构造 Session 对象返回
        """
        ...

    def get_session(self) -> Session:
        """获取已登录的会话（惰性登录，首次调用时触发）"""
        if self._session is None:
            self._session = self.login()
        return self._session

    # ──────────────────────────────────────────────
    # 请求发送
    # ──────────────────────────────────────────────

    @abstractmethod
    def send_request(
        self,
        url: str,
        method: str = "GET",
        params: dict = None,
        headers: dict = None,
        files: dict = None,
    ) -> requests.Response:
        """
        用已登录的会话发送 HTTP 请求。

        子类实现要点：
          - 拼接 base_url + url
          - 注入会话 cookies/headers
          - 发送请求，返回 requests.Response
          - 请求失败（连接拒绝等）应抛异常，不要吞掉
        """
        ...

    # ──────────────────────────────────────────────
    # 夹具管理（业务数据工厂）
    # ──────────────────────────────────────────────

    def create_fixture(self, fixture_name: str) -> FixtureRecord:
        """
        按夹具名创建测试数据。

        默认实现：从 self.config["fixtures"][fixture_name] 读取配置，
        调用同名工厂方法。

        子类可以覆盖此方法实现更复杂的逻辑。
        """
        raise NotImplementedError(
            f"适配器 '{self.name}' 不支持夹具 '{fixture_name}'。"
            f"请在 adapters/{self.name}/factories/ 下实现对应工厂。"
        )

    def destroy_fixture(self, record: FixtureRecord):
        """按夹具记录清理测试数据。子类实现具体清理逻辑。"""
        raise NotImplementedError(
            f"适配器 '{self.name}' 未实现夹具清理逻辑。"
        )
