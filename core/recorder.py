"""
gtest HTTP 录制器 — 录制真实请求，回放生成用例

工作流程：
  1. 录制：启动录制 → 执行操作 → 自动捕获请求/响应 → 生成用例 JSON
  2. 回放：从录制的用例中提取参数，生成可执行的套件

用例：
  1. 代理模式下所有请求自动录制（自动模式）
  2. 手动录制指定 URL（指定模式）
"""

import json
import time
import logging
from typing import Any
from pathlib import Path

logger = logging.getLogger("gtest.recorder")


class HttpRecorder:
    """
    HTTP 录制器 — 录制真实请求并生成测试用例。

    用法：
      recorder = HttpRecorder(output_path="suites/rmp/recorded.json")
      recorder.start()
      # ... 执行操作（通过适配器发请求）...
      recorder.stop()
      # 录制的用例已写入 output_path
    """

    def __init__(self, output_path: str = None, adapter_name: str = "rmp"):
        self._output_path = Path(output_path or f"suites/{adapter_name}/recorded.json")
        self._adapter_name = adapter_name
        self._recording = False
        self._cases: list[dict] = []
        self._counter = 0

    def start(self):
        """开始录制"""
        self._recording = True
        self._cases = []
        self._counter = 0
        logger.info(f"HTTP 录制开始 → {self._output_path}")

    def stop(self):
        """停止录制并写入文件"""
        self._recording = False
        if self._cases:
            self._output_path.parent.mkdir(parents=True, exist_ok=True)
            suite = {
                "name": f"录制套件 ({self._adapter_name})",
                "adapter": self._adapter_name,
                "cases": self._cases,
            }
            with open(self._output_path, "w", encoding="utf-8") as f:
                json.dump(suite, f, ensure_ascii=False, indent=2)
            logger.info(f"录制完成: {len(self._cases)} 条用例 → {self._output_path}")
        else:
            logger.warning("录制结束但未捕获到任何请求")

    def record_request(self, url: str, method: str, params: dict = None,
                       response_body: dict = None, status_code: int = 200):
        """
        记录一次请求/响应（由适配器或 runner 调用）。

        :param url: 请求 URL
        :param method: HTTP 方法
        :param params: 请求参数
        :param response_body: 响应 body（已解析的 dict）
        :param status_code: HTTP 状态码
        """
        if not self._recording:
            return

        self._counter += 1
        case = {
            "id": f"R{self._counter:03d}",
            "name": f"录制-{method}-{url.split('/')[-1] or 'root'}",
            "url": self._extract_path(url),
            "method": method,
            "params": params or {},
            "assert": {
                "status": status_code,
            },
            "recorded_at": int(time.time()),
            "_recorded": True,  # 标记为录制用例，后续可筛选
        }

        # 从响应中提取可复用的断言
        if response_body and isinstance(response_body, dict):
            self._auto_assert(case, response_body)

        self._cases.append(case)
        logger.debug(f"  录制: {method} {case['url']}")

    def _extract_path(self, full_url: str) -> str:
        """从完整 URL 提取路径部分（去掉 base_url）"""
        # 简单的路径提取：找到 /api/ 之后的部分
        idx = full_url.find("/api/")
        if idx >= 0:
            return full_url[idx:]
        # 回退：去掉协议和域名
        if "://" in full_url:
            path = full_url.split("://", 1)[1]
            if "/" in path:
                path = "/" + path.split("/", 1)[1]
            return path or "/"
        return full_url

    def _auto_assert(self, case: dict, body: dict):
        """从响应中自动生成结构化断言"""
        code = body.get("code")
        if code is not None:
            case["assert"]["jsonpath"] = {
                "$.code": {"eq": code},
            }

        # 如果有 data 字段，自动记录 key 类型
        data = body.get("data")
        if isinstance(data, dict):
            auto_jp = {}
            for key, val in data.items():
                if isinstance(val, (int, float)):
                    auto_jp[f"$.data.{key}"] = {"type": "float" if isinstance(val, float) else "int"}
                elif isinstance(val, list):
                    auto_jp[f"$.data.{key}"] = {"type": "list"}
                elif isinstance(val, str):
                    auto_jp[f"$.data.{key}"] = {"type": "str"}
            if auto_jp:
                case["assert"]["jsonpath"].update(auto_jp)

        elif isinstance(data, list) and data:
            case["assert"]["jsonpath"][".data"] = {"type": "list", "length_gt": 0}

    def get_cases(self) -> list[dict]:
        """获取录制的用例列表"""
        return list(self._cases)

    def export_for_replay(self, output_path: str = None):
        """
        导出为可执行套件（去掉录制标记，加入可执行断言）。

        :param output_path: 输出路径（默认覆盖原文件）
        """
        path = Path(output_path or self._output_path)
        if not self._cases:
            logger.warning("没有录制的用例可导出")
            return

        # 清理录制标记
        clean_cases = []
        for case in self._cases:
            clean = {k: v for k, v in case.items() if not k.startswith("_")}
            clean_cases.append(clean)

        suite = {
            "name": f"回放套件 ({self._adapter_name})",
            "adapter": self._adapter_name,
            "cases": clean_cases,
        }

        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(suite, f, ensure_ascii=False, indent=2)

        logger.info(f"回放套件已导出: {path}")
