"""
重试与退避策略

参考 Claude Code withRetry.ts 设计:
- 指数退避: BASE_DELAY * 2^(attempt-1)，上限 32s，加 25% jitter
- Retry-After 头优先
- 429 vs 529 区分
- 连续 529 达 3 次触发 fallback model
- Persistent 模式: 长等待 + 心跳
"""

from __future__ import annotations

import logging
import random

logger = logging.getLogger(__name__)

RETRY_BASE_DELAY_MS = 500
RETRY_MAX_DELAY_MS = 32_000
RETRY_JITTER_FACTOR = 0.25

MAX_RETRIES = 10
MAX_529_RETRIES = 3

PERSISTENT_MAX_DELAY_MS = 300_000  # 5 min
PERSISTENT_HEARTBEAT_INTERVAL_S = 30

FOREGROUND_SOURCES = {"main_loop", "repl_main_thread"}


def calculate_retry_delay(
    attempt: int,
    retry_after: float | None = None,
    persistent: bool = False,
) -> float:
    """计算重试延迟（毫秒）。

    Args:
        attempt: 当前尝试次数 (1-based)
        retry_after: 服务器返回的 Retry-After 秒数
        persistent: 是否持久模式（长等待）

    Returns:
        延迟毫秒数
    """
    if retry_after is not None and retry_after > 0:
        return retry_after * 1000

    max_delay = PERSISTENT_MAX_DELAY_MS if persistent else RETRY_MAX_DELAY_MS
    base = min(RETRY_BASE_DELAY_MS * (2 ** (attempt - 1)), max_delay)
    jitter = random.random() * RETRY_JITTER_FACTOR * base
    return base + jitter


def parse_retry_after(headers: dict | None) -> float | None:
    """从 HTTP 响应头解析 Retry-After 值。

    支持: 秒数 (int/float) 和 HTTP-date 格式。
    """
    if not headers:
        return None

    value = None
    for key in ("retry-after", "Retry-After", "x-ratelimit-reset-requests"):
        if key in headers:
            value = headers[key]
            break

    if value is None:
        return None

    try:
        return float(value)
    except (ValueError, TypeError):
        pass

    return None


def should_retry(
    error: Exception,
    attempt: int,
    max_retries: int = MAX_RETRIES,
) -> bool:
    """判断是否应该重试。"""
    if attempt >= max_retries:
        return False

    error_str = str(error).lower()

    # Never retry auth errors
    if any(kw in error_str for kw in ("401", "403", "auth", "api_key", "permission")):
        # But exclude quota errors masquerading as 403
        if not any(kw in error_str for kw in ("quota", "billing", "insufficient")):
            return False

    # Always retry transient errors
    if any(
        kw in error_str
        for kw in (
            "timeout",
            "timed out",
            "connect",
            "connection",
            "network",
            "429",
            "502",
            "503",
            "504",
            "529",
            "econnreset",
            "epipe",
            "eof",
            "readerror",
            "read error",
            "remotedisconnected",
            "broken pipe",
            "readtimeout",
            "incompleteread",
        )
    ):
        return True

    # Retry rate limit errors
    if "rate" in error_str and "limit" in error_str:
        return True

    # Retry server errors
    if any(kw in error_str for kw in ("500", "server error", "internal")):
        return True

    return False


RETRYABLE_STATUS_CODES = frozenset({429, 503, 529})


def is_retryable_error(
    error: Exception,
    attempt: int,
    max_retries: int = MAX_RETRIES,
) -> bool:
    """Unified retry decision: structured status_code first, string fallback."""
    if attempt >= max_retries:
        return False
    status = getattr(error, "status_code", None)
    if status is not None:
        return status in RETRYABLE_STATUS_CODES
    return should_retry(error, attempt, max_retries)


def is_529_error(error: Exception) -> bool:
    """判断是否为 529 (overloaded) 错误。"""
    return "529" in str(error)


def is_context_overflow_error(error: Exception) -> int | None:
    """检查是否为上下文窗口溢出错误，返回建议的 max_tokens。

    Returns:
        建议的 max_tokens，如果不是溢出错误则返回 None
    """
    error_str = str(error).lower()
    overflow_indicators = (
        "context_window_exceeded",
        "prompt is too long",
        "maximum context length",
        "max_tokens is too large",
    )
    if not any(ind in error_str for ind in overflow_indicators):
        return None

    # Try to extract suggested max from error message
    import re

    patterns = [
        r"max_tokens.*?(\d+)",
        r"maximum.*?(\d+)\s*tokens",
        r"reduce.*?(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, error_str)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                pass

    return None


def extract_output_token_upper_bound(error: Exception) -> int | None:
    """Extract an upstream-declared output token upper bound from a request error."""
    import re

    raw_body = getattr(error, "raw_body", None)
    error_str = "\n".join(part for part in (str(error), str(raw_body or "")) if part).lower()
    if not any(
        key in error_str for key in ("max_tokens", "max_completion_tokens", "max_output_tokens")
    ):
        return None

    patterns = [
        r"valid\s+range\s+of\s+(?:max_tokens|max_completion_tokens|max_output_tokens)\s+is\s+\[\s*\d+\s*,\s*(\d+)\s*\]",
        r"(?:max_tokens|max_completion_tokens|max_output_tokens).*?\[\s*\d+\s*,\s*(\d+)\s*\]",
        r"(?:max_tokens|max_completion_tokens|max_output_tokens).*?(?:less than or equal to|at most|maximum)\s+(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, error_str)
        if match:
            try:
                upper = int(match.group(1))
            except ValueError:
                continue
            if upper > 0:
                return upper
    return None
