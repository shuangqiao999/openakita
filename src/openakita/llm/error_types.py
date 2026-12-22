"""LLM 错误分类枚举。

将原先散落在 LLMProvider._classify_error (字符串返回) 和
LLMClient._resolve_providers_with_fallback / _friendly_error_hint (字符串比较)
中的错误分类统一为枚举，消除拼写风险并提供单一分类入口。
"""

from __future__ import annotations

from enum import StrEnum


class FailoverReason(StrEnum):
    """LLM 端点错误分类。

    值与原 ``LLMProvider._error_category`` 字符串保持一致，
    确保 ``mark_unhealthy(category=...)`` 等现有调用无需改签名。
    """

    QUOTA = "quota"
    AUTH = "auth"
    STRUCTURAL = "structural"
    TRANSIENT = "transient"
    CONTENT_SAFETY = "content_safety"
    UNKNOWN = "unknown"


def classify_error_text(error: str) -> FailoverReason:
    """Classify an upstream LLM error string into a FailoverReason.

    Single source of truth shared by LLMProvider and LLMClient callers.
    Priority: content_safety > quota > auth > transient(rate limit) >
    structural > transient(network) > unknown.
    """
    err_lower = (error or "").lower()

    if any(
        kw in err_lower
        for kw in (
            "data_inspection",
            "datainspectionfailed",
            "inappropriate content",
            "content_filter",
        )
    ):
        return FailoverReason.CONTENT_SAFETY
    if any(
        kw in err_lower
        for kw in (
            "allocationquota",
            "freetieronly",
            "insufficientquota",
            "insufficient_quota",
            "insufficient balance",
            "balance insufficient",
            "account balance",
            "quota_exceeded",
            "quota exceeded",
            "payment required",
            "billing",
            "free tier",
            "free_tier",
            "quota",
            "tokens.total",
            "business.total",
            "exceeded your current",
            "api error (402)",
            "http 402",
            "(402)",
            "余额不足",
            "额度不足",
            "额度已用尽",
            "账户余额",
            "请充值",
        )
    ):
        return FailoverReason.QUOTA
    if any(
        kw in err_lower
        for kw in (
            "auth",
            "appidnoautherror",
            "noauth",
            "unauthorized",
            "401",
            "403",
            "api_key",
            "invalid key",
            "permission",
        )
    ):
        return FailoverReason.AUTH
    if any(
        kw in err_lower
        for kw in (
            "rate limit",
            "rate_limit",
            "too many requests",
            "rate reaches maximum",
            "request rate",
            "(429)",
        )
    ):
        return FailoverReason.TRANSIENT
    if any(
        kw in err_lower
        for kw in (
            "invalid_request",
            "invalid_parameter",
            "invalid function response",
            "messages with role",
            "must be a response",
            "does not support",
            "not supported",
            "(400)",
            "(413)",
            "payload too large",
            "request entity too large",
            "larger than allowed",
            "exceed_context_size",
            "exceeds the available context",
            "maximum context length",
            "prompt is too long",
            "too many tokens",
        )
    ):
        return FailoverReason.STRUCTURAL
    if any(
        kw in err_lower
        for kw in (
            "timeout",
            "timed out",
            "connect",
            "connection",
            "network",
            "unreachable",
            "reset",
            "eof",
            "broken pipe",
            "502",
            "503",
            "504",
            "529",
        )
    ):
        return FailoverReason.TRANSIENT
    return FailoverReason.UNKNOWN
