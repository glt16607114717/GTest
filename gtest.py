#!/usr/bin/env python
"""
gtest — 通用测试框架 CLI 入口

用法：
  python gtest.py run suites/rmp/xxx.json          # 执行套件
  python gtest.py run suites/rmp/xxx.json --verbose # 详细日志
  python gtest.py list suites/rmp/                  # 列出套件中的用例
  python gtest.py case suites/rmp/xxx.json S01      # 只跑单条用例

适配器选择由套件 JSON 中的 "adapter" 字段决定（rmp/aios）。
"""

import sys
import os
import json
import logging
import argparse

# Windows GBK 控制台兜底：emoji 输出会炸 UnicodeEncodeError（报告落盘前崩掉），
# 强制 stdout/stderr 走 UTF-8（errors=replace 保证永不崩）
if sys.stdout and hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
if sys.stderr and hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# 把 gtest 根目录加入 sys.path，保证 import 正常
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.orchestrator import SuiteRunner, RunOptions, register_adapter, get_adapter
from core.suite import Suite, CaseResult
from core.reporter import Reporter


def _setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    # requests 内部日志降噪
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def _register_adapters():
    """注册所有内置适配器"""
    try:
        from adapters.rmp.adapter import RmpAdapter
        register_adapter("rmp", RmpAdapter)
    except ImportError as e:
        logging.debug(f"RMP 适配器未加载: {e}")
    try:
        from adapters.aios.adapter import AiosAdapter
        register_adapter("aios", AiosAdapter)
    except ImportError as e:
        logging.debug(f"AI-OS 适配器未加载: {e}")
    try:
        from adapters.http.adapter import HttpAdapter
        register_adapter("http", HttpAdapter)
    except ImportError as e:
        logging.debug(f"HTTP 适配器未加载: {e}")
    # 注意：electron 适配器不走 register_adapter（无 get_session 契约），
    # 走专用子命令 gtest.py electron（cmd_electron 直连，见下）


def cmd_run(args):
    """执行套件"""
    _setup_logging(args.verbose)
    _register_adapters()

    suite = Suite.from_file(args.suite)
    adapter_name = suite.adapter

    try:
        AdapterCls = get_adapter(adapter_name)
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(2)

    adapter_config = suite.adapter_config or {"base_url": suite.base_url}
    # 将套件级 accounts 传递给 adapter（多账号密码映射）
    if suite.accounts:
        adapter_config.setdefault("accounts", {}).update(suite.accounts)
    adapter = AdapterCls(adapter_config)

    options = RunOptions(
        fail_fast=args.fail_fast,
        verbose=args.verbose,
        output_dir=args.output or "",
        retry=args.retry,
        retry_interval=args.retry_interval,
    )
    runner = SuiteRunner(adapter, options)

    # RMP-docs 同步元数据（可选）
    rmp_docs_meta = None
    if args.rmp_docs:
        try:
            rmp_docs_meta = json.loads(args.rmp_docs)
            rmp_docs_meta.setdefault("sync_to_rmp_docs", True)
        except json.JSONDecodeError as e:
            print(f"⚠️ --rmp-docs JSON 解析失败: {e}", file=sys.stderr)

    suite = runner.run(args.suite, rmp_docs_meta=rmp_docs_meta)

    # 结构化输出：最后输出一行 JSON summary，供 Agent 解析
    summary = suite.summary()
    failures = []
    for r in suite.results:
        if r.passed or r.skipped:
            continue
        failure = {"id": r.case_id, "name": r.name, "error": (r.error or "")[:200]}
        # 前端测试失败时带上截图路径
        screenshot = getattr(r, "screenshot_path", None) or getattr(getattr(r, "raw_result", None), "screenshot_path", None)
        if screenshot:
            failure["screenshot"] = screenshot
        failures.append(failure)
    output = {
        "exit_code": 1 if summary["failed"] > 0 else 0,
        "passed": summary["passed"],
        "failed": summary["failed"],
        "skipped": summary["skipped"],
        "total": summary["total"],
        "failures": failures,
    }
    # 覆盖矩阵摘要（套件配置了 acceptance_criteria 时输出）
    if getattr(suite, "acceptance_criteria", None):
        covered_ids = set()
        for case in suite.cases:
            for cid in (case._raw.get("coverage") or []):
                covered_ids.add(cid)
        all_ids = [item.get("id", "") for item in suite.acceptance_criteria]
        uncovered = [cid for cid in all_ids if cid not in covered_ids]
        output["coverage_matrix"] = {
            "total_criteria": len(all_ids),
            "covered": len(all_ids) - len(uncovered),
            "uncovered_ids": uncovered,
        }
    # 找最新报告路径
    import glob
    reports = glob.glob(os.path.join(os.path.dirname(ROOT), "GTest", "reports", "*.md"))
    if reports:
        output["report_path"] = max(reports, key=os.path.getmtime)
    if rmp_docs_meta and rmp_docs_meta.get("sync_to_rmp_docs"):
        output["rmp_docs_synced"] = True

    print("\n" + json.dumps(output, ensure_ascii=False))

    if summary["failed"] > 0:
        sys.exit(1)


def cmd_list(args):
    """列出套件中的用例"""
    suite = Suite.from_file(args.suite)
    print(f"套件: {suite.name}")
    print(f"适配器: {suite.adapter}")
    print(f"环境: {suite.env}")
    print(f"用例数: {len(suite.cases)}")
    print()
    print(f"{'ID':<8} {'名称':<40} {'方法':<8} {'URL':<50} {'依赖':<15} {'夹具':<15}")
    print("-" * 136)
    for c in suite.cases:
        print(f"{c.id:<8} {c.name:<40} {c.method:<8} {c.url:<50} {','.join(c.depends_on) or '-':<15} {','.join(c.fixtures) or '-':<15}")


def cmd_case(args):
    """只跑单条用例"""
    _setup_logging(args.verbose)
    _register_adapters()

    suite = Suite.from_file(args.suite)
    # 过滤出指定用例
    suite.cases = [c for c in suite.cases if c.id == args.case_id]
    if not suite.cases:
        print(f"❌ 用例 {args.case_id} 不存在", file=sys.stderr)
        sys.exit(2)

    AdapterCls = get_adapter(suite.adapter)
    adapter = AdapterCls(suite.adapter_config or {"base_url": suite.base_url})
    options = RunOptions(verbose=args.verbose, output_dir=args.output or "")
    runner = SuiteRunner(adapter, options)
    runner.run(args.suite)


def cmd_web(args):
    """前端三层测试（Playwright）"""
    _setup_logging(args.verbose)
    wlog = logging.getLogger("gtest.web")

    from adapters.web.adapter import PlaywrightAdapter

    suite = Suite.from_file(args.suite)
    adapter_config = suite.adapter_config or {"base_url": suite.base_url}
    if suite.accounts:
        adapter_config.setdefault("accounts", {}).update(suite.accounts)
    adapter = PlaywrightAdapter(adapter_config)

    wlog.info(f"前端测试: {suite.name} ({len(suite.cases)} 步操作)")
    adapter.start()

    results = []
    for case in suite.cases:
        wlog.info(f"  ▶️ {case.id} — {case.name}")
        try:
            step_result = adapter.execute_case(case._raw)
            result = CaseResult(
                case_id=case.id,
                name=case.name,
                passed=step_result.passed,
                duration_ms=step_result.duration_ms,
                status_code=0,
                assertions=[],
                error=step_result.error,
            )
            # 保存失败截图路径到 raw_result，供结构化输出
            if not step_result.passed and step_result.screenshot_path:
                result.raw_result = step_result
            if not step_result.passed:
                suite.mark_failed(case.id)
        except Exception as exc:
            result = CaseResult(
                case_id=case.id,
                name=case.name,
                passed=False,
                error=str(exc),
            )
            suite.mark_failed(case.id)

        results.append(result)
        icon = "✅" if result.passed else "❌"
        wlog.info(f"  {icon} {case.id} — {result.passed} ({result.duration_ms:.0f}ms)")

    adapter.stop()

    # 生成报告
    suite.results = results
    summary = suite.summary()
    reporter = Reporter(args.output or "")
    json_path, md_path = reporter.generate(suite)

    wlog.info(
        f"执行完成: {summary['passed']}/{summary['total']} 通过, "
        f"{summary['failed']} 失败"
    )
    print(f"\n📄 JSON: {json_path}")
    print(f"📄 Markdown: {md_path}")

    # 结构化输出：最后输出一行 JSON summary，供 Agent 解析
    failures = []
    for r in results:
        if r.passed or r.skipped:
            continue
        failure = {"id": r.case_id, "name": r.name, "error": (r.error or "")[:200]}
        # 前端测试失败时带上截图路径
        raw = getattr(r, "raw_result", None)
        if raw and getattr(raw, "screenshot_path", None):
            failure["screenshot"] = raw.screenshot_path
        failures.append(failure)

    web_output = {
        "exit_code": 1 if summary["failed"] > 0 else 0,
        "passed": summary["passed"],
        "failed": summary["failed"],
        "skipped": summary.get("skipped", 0),
        "total": summary["total"],
        "failures": failures,
        "report_path": md_path,
    }
    print("\n" + json.dumps(web_output, ensure_ascii=False))

    if summary["failed"] > 0:
        sys.exit(1)


def cmd_electron(args):
    """桌面应用测试（Playwright Electron，GCode 专用起点）"""
    _setup_logging(args.verbose)
    elog = logging.getLogger("gtest.electron")

    from adapters.electron.adapter import ElectronAdapter

    suite = Suite.from_file(args.suite)
    adapter = ElectronAdapter(suite.adapter_config or {})
    elog.info(f"桌面测试: {suite.name} ({len(suite.cases)} 用例)")

    # 启动被测应用（失败直接报错，不静默）
    adapter.setup()
    results = []
    try:
        for case in suite.cases:
            elog.info(f"  ▶️ {case.id} — {case.name}")
            try:
                step_result = adapter.execute_case(case._raw)
                result = CaseResult(
                    case_id=case.id,
                    name=case.name,
                    passed=step_result.passed,
                    duration_ms=step_result.duration_ms,
                    status_code=0,
                    assertions=[],
                    error=step_result.error,
                )
                if not step_result.passed and step_result.screenshot_path:
                    result.raw_result = step_result
                if not step_result.passed:
                    suite.mark_failed(case.id)
            except Exception as exc:
                result = CaseResult(
                    case_id=case.id,
                    name=case.name,
                    passed=False,
                    error=str(exc),
                )
                suite.mark_failed(case.id)

            results.append(result)
            icon = "✅" if result.passed else "❌"
            elog.info(f"  {icon} {case.id} — {result.passed} ({result.duration_ms:.0f}ms)")
    finally:
        adapter.teardown()

    # 生成报告（复用 web 的报告体系）
    suite.results = results
    summary = suite.summary()
    reporter = Reporter(args.output or "")
    json_path, md_path = reporter.generate(suite)

    elog.info(
        f"执行完成: {summary['passed']}/{summary['total']} 通过, "
        f"{summary['failed']} 失败"
    )
    print(f"\n📄 JSON: {json_path}")
    print(f"📄 Markdown: {md_path}")

    # 结构化输出（与 cmd_web 同构，供 Agent 解析）
    failures = []
    for r in results:
        if r.passed or r.skipped:
            continue
        failure = {"id": r.case_id, "name": r.name, "error": (r.error or "")[:200]}
        raw = getattr(r, "raw_result", None)
        if raw and getattr(raw, "screenshot_path", None):
            failure["screenshot"] = raw.screenshot_path
        failures.append(failure)

    electron_output = {
        "exit_code": 1 if summary["failed"] > 0 else 0,
        "passed": summary["passed"],
        "failed": summary["failed"],
        "skipped": summary.get("skipped", 0),
        "total": summary["total"],
        "failures": failures,
        "report_path": md_path,
    }
    print("\n" + json.dumps(electron_output, ensure_ascii=False))

    if summary["failed"] > 0:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        prog="gtest",
        description="通用测试框架 — 结构化断言 + 夹具管理 + 自动报告",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # run
    p_run = sub.add_parser("run", help="执行套件")
    p_run.add_argument("suite", help="套件 JSON 文件路径")
    p_run.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    p_run.add_argument("--fail-fast", action="store_true", help="首个失败即停止")
    p_run.add_argument("--output", "-o", help="报告输出目录")
    p_run.add_argument("--retry", type=int, default=0, help="失败重试次数（0=不重试）")
    p_run.add_argument("--retry-interval", type=float, default=1.0, help="重试间隔秒数")
    p_run.add_argument("--rmp-docs", help="同步报告到 RMP-docs，传 JSON 元数据")
    p_run.set_defaults(func=cmd_run)

    # list
    p_list = sub.add_parser("list", help="列出套件中的用例")
    p_list.add_argument("suite", help="套件 JSON 文件路径")
    p_list.set_defaults(func=cmd_list)

    # case
    p_case = sub.add_parser("case", help="只执行单条用例")
    p_case.add_argument("suite", help="套件 JSON 文件路径")
    p_case.add_argument("case_id", help="用例 ID")
    p_case.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    p_case.add_argument("--output", "-o", help="报告输出目录")
    p_case.set_defaults(func=cmd_case)

    # web — 前端三层测试
    p_web = sub.add_parser("web", help="前端 Playwright 三层测试")
    p_web.add_argument("suite", help="前端测试套件 JSON 文件路径")
    p_web.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    p_web.add_argument("--output", "-o", help="报告输出目录")
    p_web.set_defaults(func=cmd_web)

    # electron — 桌面应用测试
    p_el = sub.add_parser("electron", help="桌面应用 Electron 测试（Playwright）")
    p_el.add_argument("suite", help="桌面测试套件 JSON 文件路径")
    p_el.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    p_el.add_argument("--output", "-o", help="报告输出目录")
    p_el.set_defaults(func=cmd_electron)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
