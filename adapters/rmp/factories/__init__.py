"""
RMP 数据工厂 — 通过 API 创建/清理测试数据

每个工厂函数负责：
  1. 调用 RMP 接口创建真实测试数据
  2. 从响应中提取 entity_id
  3. 返回 FixtureRecord（含清理所需信息）

工厂注册表 FACTORIES 被 RmpAdapter.create_fixture() 调用。

框架会自动把夹具变量注入上下文，用例可直接用 ${customer_name} 等。

插件扩展：可通过 register_factory("rmp", "robot", fn) 注册新工厂。
"""

import time
import random
import logging

from adapters.base import FixtureRecord

logger = logging.getLogger("gtest.rmp.factories")


# ──────────────────────────────────────────────
# 工厂函数：每个函数接收 adapter 实例，返回 FixtureRecord
# ──────────────────────────────────────────────

def factory_customer(adapter) -> FixtureRecord:
    """
    创建测试客户。

    依赖：/api/admin/customer-manage/add 接口
    注入上下文变量：${customer}, ${customer_id}, ${customer_name}, ${customer_phone}

    注意：客户创建需要较多必填字段，工厂提供合理默认值。
    """
    fixture_cfg = adapter.config.get("fixtures", {}).get("customer", {})

    ts = int(time.time())
    name = fixture_cfg.get("name", f"gtest-{ts}")
    phone = fixture_cfg.get("phone", f"138{random.randint(10000000, 99999999)}")

    resp = adapter.send_request(
        url="/api/admin/customer-manage/add",
        method="POST",
        params={
            "salesman_user_id": fixture_cfg.get("salesman_user_id", 602),
            "customer_name": name,
            "customer_short_name": name[:20],
            "province": fixture_cfg.get("province", "广东省"),
            "city": fixture_cfg.get("city", "深圳市"),
            "address": fixture_cfg.get("address", "南山区科技园"),
            "insure": fixture_cfg.get("insure", 100),
        },
    )

    body = resp.json()
    customer_id = (
        body.get("data", {}).get("id")
        or body.get("data", {}).get("customer_id")
        or body.get("id")
    )
    if not customer_id:
        raise RuntimeError(f"创建客户失败: 返回中无 id, body={body}")

    logger.debug(f"客户创建成功: id={customer_id}, name={name}")
    return FixtureRecord(
        name="customer",
        entity_type="customer",
        entity_id=customer_id,
        extra={"name": name, "phone": phone},
    )


def factory_dept(adapter) -> FixtureRecord:
    """
    创建测试部门。

    依赖：/api/admin/department-manage/add 接口
    注入上下文变量：${dept}, ${dept_id}, ${dept_name}

    清理：通过 /api/admin/department-manage/delete 软删除
    """
    fixture_cfg = adapter.config.get("fixtures", {}).get("dept", {})

    ts = int(time.time())
    name = fixture_cfg.get("name", f"gtest部门-{ts}")

    resp = adapter.send_request(
        url="/api/admin/department-manage/add",
        method="POST",
        params={
            "department_name": name,
            "fid": fixture_cfg.get("fid", 0),
            "sort": fixture_cfg.get("sort", 999),
        },
    )

    body = resp.json()
    dept_id = body.get("data", {}).get("id") or body.get("id")
    if not dept_id:
        raise RuntimeError(f"创建部门失败: body={body}")

    logger.debug(f"部门创建成功: id={dept_id}, name={name}")
    return FixtureRecord(
        name="dept",
        entity_type="dept",
        entity_id=dept_id,
        extra={"name": name},
    )


def factory_work_station(adapter) -> FixtureRecord:
    """
    创建测试工位。

    依赖：/api/admin/work-station/add 接口（需确认实际路由）
    注入上下文变量：${work_station}, ${work_station_id}
    """
    fixture_cfg = adapter.config.get("fixtures", {}).get("work_station", {})

    ts = int(time.time())
    name = fixture_cfg.get("name", f"gtest工位-{ts}")
    # 工位通常需要关联客户和部门
    customer_id = fixture_cfg.get("customer_id", 0)
    company_id = fixture_cfg.get("company_id", 0)

    resp = adapter.send_request(
        url="/api/admin/work-station/add",
        method="POST",
        params={
            "name": name,
            "customer_id": customer_id,
            "company_id": company_id,
        },
    )

    body = resp.json()
    ws_id = body.get("data", {}).get("id") or body.get("id")
    if not ws_id:
        raise RuntimeError(f"创建工位失败: body={body}")

    logger.debug(f"工位创建成功: id={ws_id}, name={name}")
    return FixtureRecord(
        name="work_station",
        entity_type="work_station",
        entity_id=ws_id,
        extra={"name": name},
    )


# ──────────────────────────────────────────────
# 工厂注册表 — 键名与用例中 fixtures 字段对应
# ──────────────────────────────────────────────
FACTORIES = {
    "customer": factory_customer,
    "dept": factory_dept,
    "work_station": factory_work_station,
}
