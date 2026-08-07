"""
GTest HTTP 工具模块

迁自 api-debug 技能，提供三个核心能力：
  1. extract_error() — 专门从 HTML 响应中提取错误消息
  2. parse_response() — 先尝试 JSON，失败且为 HTML 时走 extract_error
  3. read_stdin() — 多编码 stdin 读取
"""

import re
import sys
import json
import logging

logger = logging.getLogger("gtest.http")


def extract_error(text: str) -> dict:
    """
    专门从 HTML 响应中提取错误消息。

    调用条件：parse_response() 中 JSON 解析失败、且确认返回内容是 HTML 时才调用。

    服务端异常页（如 ThinkPHP debug 页、PHP 致命错误）常以 [数字] 消息 的
    形式承载错误码，例如 "[0]PDOException in Xxx.php line 123"。

    解析优先级：
      1. 形如 [数字] 消息 的结构（ThinkPHP 异常页、PHP 致命错误常见）
      2. <h1>/<h2>/<title> 标签中的文本
      3. 去标签后的纯文本（兜底）

    Returns:
        {"code": int, "message": str}，提取不到错误码时 code=0
    """
    # 去 style/script 块，避免 CSS/JS 噪音干扰正则匹配
    body = re.sub(r"<(style|script)[^>]*>.*?</\1>", "", text, flags=re.DOTALL | re.IGNORECASE)
    # 标签转空格（防止 [0] 与消息粘连），再压缩空白，得到纯文本
    plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()

    code = 0
    raw_message = ""

    # 优先级 1：匹配 [数字] 消息（如 [0]PDOException / [500] Internal Server Error）
    # 允许方括号与数字间有空格（如 [ 404 ]），兼容部分 PHP 异常页格式
    m = re.search(r"\[\s*(\d+)\s*\]\s*(.+)", plain)
    if m:
        code = int(m.group(1))
        raw_message = m.group(2)

    # 优先级 2：从标题标签提取（在未全量去标签的 body 上保留标签结构）
    if not raw_message:
        for tag in ("h1", "h2", "title"):
            tm = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", body, flags=re.DOTALL | re.IGNORECASE)
            if tm and tm.group(1).strip():
                raw_message = tm.group(1)
                break

    # 优先级 3：兜底使用纯文本
    if not raw_message:
        raw_message = plain

    # 统一清理：去残留标签、压缩空白、截断防刷屏
    message = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", raw_message)).strip()
    if len(message) > 300:
        message = message[:300] + "..."

    return {"code": code, "message": message}


def is_html_response(text: str) -> bool:
    """
    判断响应内容是否为 HTML。

    判断依据（满足任一即可）：
      - 内容包含 <html、<body、<head 标签
      - 内容包含 <div 且有大量标签字符（标签占比高）
    """
    if not text:
        return False
    text_lower = text.lower().lstrip()
    # 明确的 HTML 文档标记
    if text_lower.startswith("<!doctype html") or text_lower.startswith("<html"):
        return True
    # 包含 <body 或 <head 标签
    if "<body" in text_lower or "<head" in text_lower:
        return True
    # 标签密度判断：标签字符占比高说明是 HTML
    tag_chars = len(re.findall(r"<[^>]+>", text))
    if tag_chars > 5 and tag_chars / max(len(text), 1) > 0.1:
        return True
    return False


def parse_response(resp):
    """
    解析 HTTP 响应并返回结构化结果。

    解析策略（严格按顺序）：
      1. 先尝试 JSON 解析（不信任 Content-Type，服务端异常时常误报 json）
      2. JSON 解析失败 → 检查是否为 HTML
      3. 确认为 HTML → 调用 extract_error 提取错误消息
      4. 非 HTML 的非 JSON 响应 → 返回原始文本片段

    Returns:
        dict: 成功解析时 {"ok": True, "json": <parsed>, "status_code": int}
              HTML 错误页时 {"ok": False, "error": {...}, "status_code": int, "is_html_error": True}
              其他非 JSON 时 {"ok": False, "error": {...}, "status_code": int}
    """
    status_code = resp.status_code

    # 步骤 1：先尝试 JSON 解析
    try:
        result = resp.json()
        return {"ok": True, "json": result, "status_code": status_code}
    except (ValueError, Exception):
        pass

    # 步骤 2：JSON 解析失败，取原始文本
    raw_text = resp.text or ""

    # 步骤 3：确认是否为 HTML，是则走 extract_error
    if is_html_response(raw_text):
        err = extract_error(raw_text)
        logger.warning(
            f"[HTML 错误页] HTTP {status_code}, "
            f"提取错误: code={err['code']}, message={err['message']}"
        )
        return {
            "ok": False,
            "error": err,
            "status_code": status_code,
            "is_html_error": True,
        }

    # 步骤 4：非 HTML 的非 JSON 响应（如纯文本、空响应）
    snippet = raw_text.strip()[:300] if raw_text.strip() else "(空响应)"
    logger.warning(f"[非 JSON 响应] HTTP {status_code}, 内容: {snippet}")
    return {
        "ok": False,
        "error": {"code": 0, "message": snippet},
        "status_code": status_code,
    }


def read_stdin() -> str:
    """
    从 stdin 读取内容，自动探测编码。

    支持的编码：utf-8-sig（带 BOM）、utf-8、gbk
    """
    raw = sys.stdin.buffer.read()
    if not raw:
        return ""
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    # 兜底
    return raw.decode("utf-8", errors="replace")
