"""
gtest 夹具管理器 — 管理测试数据的创建与清理

生命周期：
  套件开始 → 按用例 fixtures 声明，惰性创建夹具（去重）
  用例执行 → 从夹具提取变量注入上下文
  套件结束 → 逆序清理所有夹具
"""

from dataclasses import dataclass, field
from typing import Optional

from adapters.base import BaseAdapter, FixtureRecord
from core.context import Context


class FixtureManager:
    """夹具生命周期管理器"""

    def __init__(self, adapter: BaseAdapter, context: Context):
        self._adapter = adapter
        self._context = context
        # name → FixtureRecord，一个夹具名只创建一次
        self._records: dict[str, FixtureRecord] = {}

    def ensure(self, fixture_name: str) -> FixtureRecord:
        """确保夹具已创建，未创建则惰性创建，返回记录"""
        if fixture_name in self._records:
            return self._records[fixture_name]

        # 调用适配器创建
        record = self._adapter.create_fixture(fixture_name)
        self._records[fixture_name] = record

        # 把夹具数据注入上下文：${fixture_name} → entity_id
        # 以及 ${fixture_name}_id, ${fixture_name}_type 等
        self._context.set(fixture_name, record.entity_id)
        self._context.set(f"{fixture_name}_id", record.entity_id)
        self._context.set(f"{fixture_name}_type", record.entity_type)
        for k, v in record.extra.items():
            self._context.set(f"{fixture_name}_{k}", v)

        return record

    def ensure_all(self, fixture_names: list[str]):
        """批量确保多个夹具"""
        for name in fixture_names:
            self.ensure(name)

    def teardown_all(self) -> list[str]:
        """
        逆序清理所有夹具。

        :return: 清理失败的夹具名列表（不影响其他清理）
        """
        errors: list[str] = []
        # 逆序清理（后创建的先删除，避免外键约束）
        for name in reversed(list(self._records.keys())):
            record = self._records[name]
            try:
                self._adapter.destroy_fixture(record)
            except Exception as exc:
                errors.append(f"{name}: {exc}")

        self._records.clear()
        return errors

    @property
    def active_fixtures(self) -> dict:
        return dict(self._records)
