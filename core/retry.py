"""
gtest 重试装饰器 — 用例失败后自动重试

策略：
  1. 仅重试"可重试"的失败（网络超时、断言失败可重试，参数错误不重试）
  2. 重试间隔递增（避免打满服务器）
  3. 最终结果取最后一次执行的结果
"""

import time
import logging
from functools import wraps
from typing import Callable, Any

logger = logging.getLogger("gtest.retry")


def with_retry(
    max_retries: int = 0,
    interval: float = 1.0,
    backoff: float = 1.5,
):
    """
    重试装饰器。

    :param max_retries: 最大重试次数（0 = 不重试）
    :param interval: 初始重试间隔（秒）
    :param backoff: 每次重试间隔倍增系数
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            if max_retries <= 0:
                return func(*args, **kwargs)

            last_exc = None
            delay = interval
            total_attempts = max_retries + 1  # 首次 + 重试

            for attempt in range(1, total_attempts + 1):
                try:
                    result = func(*args, **kwargs)

                    # 如果用例通过，直接返回
                    if getattr(result, "passed", True):
                        if attempt > 1:
                            logger.info(f"  🔄 第 {attempt} 次重试成功")
                        return result

                    # 用例未通过 — 判断是否可重试
                    if attempt < total_attempts:
                        error = getattr(result, "error", "")
                        if _is_retryable(error):
                            logger.debug(
                                f"  🔄 用例未通过（第 {attempt}/{total_attempts} 次），"
                                f"{delay:.1f}s 后重试: {error[:80]}"
                            )
                            time.sleep(delay)
                            delay *= backoff
                            continue

                    return result

                except Exception as exc:
                    last_exc = exc
                    if attempt < total_attempts and _is_retryable(str(exc)):
                        logger.debug(
                            f"  🔄 异常（第 {attempt}/{total_attempts} 次），"
                            f"{delay:.1f}s 后重试: {exc}"
                        )
                        time.sleep(delay)
                        delay *= backoff
                        continue
                    raise

            # 所有重试都失败了
            if last_exc:
                raise last_exc
            return result

        return wrapper
    return decorator


def _is_retryable(error: str) -> bool:
    """判断错误是否值得重试"""
    retryable_patterns = [
        "ConnectionRefused",
        "ConnectionError",
        "Timeout",
        "ReadTimeout",
        "ConnectTimeout",
        "MaxRetry",
        "ServiceUnavailable",
        "Internal Server Error",
        "500",
        "502",
        "503",
        "504",
        "断言失败",  # 断言失败也重试（可能是数据尚未同步）
    ]
    return any(p in error for p in retryable_patterns)
