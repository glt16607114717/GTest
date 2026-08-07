# GTest — 通用测试框架

> 通用引擎层 + 可插拔业务适配器。已适配 RMP 和 AI-OS 两个项目，支持 Playwright 前端三层测试。

## 端到端验证结果

```
6 条用例，6/6 全部通过 ✅
├── S01 报表列表-正常查询      ✅ JsonPath 结构化断言
├── S02 报表列表-按客户筛选    ✅ 变量提取 ${first_customer_no}
├── S03 报表列表-无数据月份    ✅ is_empty 匹配器
├── S04 报表列表-非法格式      ✅ 状态码 500 断言（反向用例）
├── S05 报表列表-统计摘要      ✅ type/gt 匹配器
└── S06 数据库断言-管理员存在  ✅ DB 断言（rowcount + 字段值）
```

## 快速开始

```bash
# 列出套件中的用例
python gtest.py list suites/rmp/smoke_test.json

# 执行套件（详细日志）
python gtest.py run suites/rmp/smoke_test.json --verbose

# 只跑单条用例
python gtest.py case suites/rmp/smoke_test.json S01

# 带数据库断言（需设置环境变量）
GTEST_DB_HOST=xxx GTEST_DB_USER=xxx GTEST_DB_PASSWORD=xxx \
python gtest.py run suites/rmp/smoke_test.json --verbose
```

## 架构

```
GTest/
├── gtest.py                       # CLI 入口（run/list/case）
├── gtest.yaml                     # 全局配置（环境/密码/适配器/执行策略）
├── pyproject.toml                 # 项目打包（pip install -e .）
│
├── core/                          # ━━━ 通用引擎层 ━━━
│   ├── assertor.py                #   断言引擎：JsonPath + 18 个匹配器
│   ├── db_assertor.py             #   数据库断言：直接查 MySQL 验证写入
│   ├── context.py                 #   变量上下文：${var} 解析 + 响应提取
│   ├── case.py                    #   用例数据模型（TestCase + CaseResult）
│   ├── fixtures.py                #   夹具管理器：惰性创建 + 逆序清理
│   ├── runner.py                  #   单用例执行器（含重试机制）
│   ├── suite.py                   #   套件编排：依赖图 DAG + 循环检测
│   ├── concurrency.py             #   并发执行器：无依赖用例并发跑
│   ├── orchestrator.py            #   套件执行器（全流程串联）
│   ├── reporter.py                #   报告器：JSON + Markdown 双输出
│   ├── coverage.py                #   覆盖率追踪：用例 ↔ 验收清单绑定
│   ├── retry.py                   #   重试装饰器：失败自动重试
│   ├── recorder.py                #   HTTP 录制/回放：降用例编写成本
│   ├── plugins.py                 #   插件系统：自定义匹配器/工厂/适配器
│   └── config.py                  #   配置加载器：gtest.yaml 解析
│
├── adapters/                      # ━━━ 业务适配层 ━━━
│   ├── base.py                    #   适配器基类（接口契约）
│   ├── rmp/                       #   RMP 适配器
│   │   ├── adapter.py             #     登录 + 请求 + 分区/环境映射
│   │   └── factories/             #     数据工厂（customer/dept/work_station）
│   ├── aios/adapter.py            #   AI-OS 适配器
│   └── web/adapter.py             #   Playwright 前端适配器（三层测试）
│
├── suites/                        # 测试套件
│   └── rmp/smoke_test.json        #   示例套件（6 条用例）
│
└── reports/                       # 自动生成的测试报告
```

## 核心能力清单

| 能力 | 模块 | 解决的痛点 |
|------|------|-----------|
| 结构化断言 | `assertor.py` | 自然语言肉眼判 → 机器判定 PASS/FAIL |
| 数据库断言 | `db_assertor.py` | 接口返回 200 ≠ 数据写对了 |
| 变量传递 | `context.py` | 多接口流程串不起来 |
| 夹具管理 | `fixtures.py` | POST 用例互相污染 |
| 依赖编排 | `suite.py` | 靠记忆执行 |
| 并发执行 | `concurrency.py` | 串行太慢 |
| 重试机制 | `retry.py` | 偶发失败导致误报 |
| 自动报告 | `reporter.py` | 事后手写报告 |
| 覆盖率追踪 | `coverage.py` | 测了多少说不清 |
| 插件扩展 | `plugins.py` | 新功能必须改核心代码 |
| HTTP 录制 | `recorder.py` | 用例编写成本高 |
| 前端测试 | `web/adapter.py` | DOM 探测不可靠 |
| 全局配置 | `config.py` + `gtest.yaml` | 硬编码环境/密码 |

## 前端三层测试策略

| 层级 | 测什么 | 依赖 testid？ | 可靠性 |
|------|--------|:---:|-------|
| L1 JS 错误检测 | 页面崩不崩 | ❌ | ⭐⭐⭐⭐⭐ |
| L2 API 拦截验证 | 前端调对接口没 | ❌ | ⭐⭐⭐⭐⭐ |
| L3 testid 功能测试 | 按钮点了有没有效果 | ✅ | ⭐⭐⭐⭐ |

L1/L2 不依赖前端改动可立即跑，L3 跟着前端 `data-testid` 铺开逐步覆盖。

## 编写测试用例

### 基础格式

```json
{
  "id": "S01",
  "name": "报表列表-正常查询",
  "url": "/api/admin/charts/robot-runtime-summary",
  "method": "GET",
  "params": {"year_month": "2025-07", "page": 1},
  "assert": {
    "status": 200,
    "jsonpath": {
      "$.code": {"eq": 200},
      "$.data.list": {"exists": true}
    }
  },
  "coverage": ["IC-001"]
}
```

### 变量提取与传递

```json
[
  {
    "id": "CREATE",
    "url": "/api/admin/customer-manage/add",
    "method": "POST",
    "params": {"name": "测试客户"},
    "extract": {"customer_id": "$.data.id"}
  },
  {
    "id": "QUERY",
    "depends_on": ["CREATE"],
    "url": "/api/admin/customer-manage/detail/${customer_id}",
    "method": "GET",
    "assert": {"jsonpath": {"$.data.name": {"eq": "测试客户"}}}
  }
]
```

### 数据库断言

```json
{
  "id": "S06",
  "url": "/api/admin/customer-manage/add",
  "method": "POST",
  "params": {"name": "gtest-测试"},
  "extract": {"customer_id": "$.data.id"},
  "db_assert": [
    {
      "name": "客户已写入数据库",
      "query": "SELECT id, name, is_delete FROM r_customer WHERE id = ${customer_id}",
      "assert": {
        "rowcount": {"gte": 1},
        "fields": {"name": {"eq": "gtest-测试"}, "is_delete": {"eq": 0}}
      }
    }
  ]
}
```

### 夹具（数据工厂）

```json
{
  "id": "S01",
  "fixtures": ["customer"],
  "url": "/api/admin/customer-manage/detail/${customer_id}"
}
```

## 依赖

```bash
pip install requests jsonpath_ng PyYAML mysql-connector-python
# 前端测试（可选）
pip install playwright && playwright install chromium
```
