"""
LLM Provider 基类

定义所有 Provider 必须实现的接口。
"""

import asyncio
import hashlib
import logging
import re
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from ..types import EndpointConfig, LLMRequest, LLMResponse, normalize_base_url

logger = logging.getLogger(__name__)


class RPMRateLimiter:
    """滑动窗口 RPM (Requests Per Minute) 限流器。

    采用 60 秒滑动窗口 + asyncio.Lock 保证并发安全。
    当请求速率超过限制时，自动等待直到窗口内有空余配额。
    """

    __slots__ = ("_rpm", "_window", "_timestamps", "_lock", "_lock_loop_id", "_blocked_until")

    def __init__(self, rpm: int):
        self._rpm = rpm
        self._window = 60.0
        self._timestamps: deque[float] = deque()
        self._lock: asyncio.Lock | None = None
        self._lock_loop_id: int | None = None
        self._blocked_until: float = 0.0

    def configure(self, rpm: int) -> None:
        """更新 RPM 配置，保留已有窗口状态以避免 reload 瞬间绕过限流。"""
        self._rpm = max(0, int(rpm or 0))

    def penalize(self, seconds: float, endpoint_name: str = "") -> None:
        """记录上游 429 后的短暂退避。

        这不是常规限流额度，只在服务商已经明确返回 rate limit 后生效，
        用来阻止多 Agent/多 LLMClient 实例继续立刻打同一个上游端点。
        """
        if seconds <= 0:
            return
        seconds = min(max(seconds, 1.0), 300.0)
        until = time.monotonic() + seconds
        if until > self._blocked_until:
            self._blocked_until = until
            tag = f" endpoint={endpoint_name}" if endpoint_name else ""
            logger.warning(f"[RPM]{tag} upstream rate limit backoff {seconds:.1f}s")

    def _get_lock(self) -> asyncio.Lock:
        """获取或创建 asyncio.Lock（绑定到当前事件循环）。"""
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            loop_id = None
        if self._lock is None or self._lock_loop_id != loop_id:
            self._lock = asyncio.Lock()
            self._lock_loop_id = loop_id
        return self._lock

    async def acquire(self, endpoint_name: str = "") -> None:
        """获取一个请求配额，必要时等待。"""
        lock = self._get_lock()
        while True:
            async with lock:
                now = time.monotonic()
                if self._blocked_until > now:
                    wait_time = self._blocked_until - now
                elif self._rpm <= 0:
                    return
                else:
                    wait_time = 0

                if wait_time <= 0:
                    while self._timestamps and self._timestamps[0] <= now - self._window:
                        self._timestamps.popleft()

                    if len(self._timestamps) < self._rpm:
                        self._timestamps.append(now)
                        return

                    oldest = self._timestamps[0]
                    wait_time = oldest + self._window - now

            tag = f" endpoint={endpoint_name}" if endpoint_name else ""
            if self._blocked_until > time.monotonic():
                logger.info(f"[RPM]{tag} upstream backoff active, waiting {wait_time:.1f}s")
            else:
                logger.info(
                    f"[RPM]{tag} rate limit reached ({self._rpm} rpm), waiting {wait_time:.1f}s"
                )
            await asyncio.sleep(max(wait_time, 0.1))


# 冷静期时长（秒）- 按错误类型区分
COOLDOWN_AUTH = 60  # 认证错误: 1 分钟（需要人工干预，但不宜锁太久）
COOLDOWN_QUOTA = 300  # 配额耗尽: 5 分钟（配额恢复通常需要数小时）
COOLDOWN_STRUCTURAL = 10  # 结构性错误: 10 秒（上层会快速识别处理）
COOLDOWN_TRANSIENT = 5  # 瞬时错误: 5 秒（超时/连接失败，很可能快速恢复）
COOLDOWN_DEFAULT = 30  # 默认: 30 秒
COOLDOWN_GLOBAL_FAILURE = 10  # 全局故障（所有端点同时失败）: 10 秒

# 渐进式冷静期退避 —— 连续失败时按次数递增
COOLDOWN_ESCALATION_STEPS = [5, 10, 20, 60]  # 5s -> 10s -> 20s -> 60s(上限)
# quota/auth 专用退避 —— 首次 5 分钟，连续失败升级到 30 分钟
COOLDOWN_QUOTA_ESCALATION = [300, 600, 1200, 1800]  # 5m -> 10m -> 20m -> 30m

# 向后兼容（旧代码引用）
COOLDOWN_EXTENDED = COOLDOWN_ESCALATION_STEPS[-1]
CONSECUTIVE_FAILURE_THRESHOLD = 3  # 保留常量以向后兼容，但不再触发 1h 冷静期
COOLDOWN_SECONDS = COOLDOWN_DEFAULT


class LLMProvider(ABC):
    """LLM Provider 基类"""

    _shared_rate_limiters: dict[str, RPMRateLimiter] = {}

    def __init__(self, config: EndpointConfig):
        self.config = config
        self._healthy = True
        self._last_error: str | None = None
        self._cooldown_until: float = 0  # 冷静期结束时间戳
        self._error_category: str = ""  # 错误分类
        # 内容为空重试标记：由 LLMClient 自愈管线维护（client.py 写入，
        # 2079 处 getattr 默认值读取）——与 _healthy/_last_error 同族，
        # 均为客户端侧状态，在基类显式声明
        self._content_error: bool = False
        self._consecutive_cooldowns: int = 0  # 连续进入冷静期次数（无成功请求间隔）
        self._is_extended_cooldown: bool = False  # 是否处于升级冷静期
        _rpm = config.rpm_limit if isinstance(config.rpm_limit, int) else 0
        self._rate_limiter: RPMRateLimiter = self._get_shared_rate_limiter(_rpm)

    def _get_shared_rate_limiter(self, rpm: int) -> RPMRateLimiter:
        """按真实上游身份共享限速器，避免多 Agent/多客户端实例绕过 RPM。"""
        key = self._rate_limit_key()
        limiter = self._shared_rate_limiters.get(key)
        if limiter is None:
            limiter = RPMRateLimiter(max(0, int(rpm or 0)))
            self._shared_rate_limiters[key] = limiter
        else:
            limiter.configure(max(0, int(rpm or 0)))
        return limiter

    def _rate_limit_key(self) -> str:
        api_key = self.config.get_api_key() or ""
        key_fingerprint = (
            hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16] if api_key else ""
        )
        base_url = normalize_base_url(self.config.base_url or "")
        return "|".join(
            [
                self.config.api_type or "",
                base_url,
                self.config.model or "",
                self.config.api_key_env or "",
                key_fingerprint,
            ]
        )

    @property
    def name(self) -> str:
        """Provider 名称"""
        return self.config.name

    @property
    def model(self) -> str:
        """模型名称"""
        return self.config.model

    @property
    def is_healthy(self) -> bool:
        """是否健康

        检查：
        1. 是否被标记为不健康
        2. 是否在冷静期内
        """
        # 冷静期结束后自动恢复健康
        if self._cooldown_until > 0 and time.time() >= self._cooldown_until:
            self._healthy = True
            self._cooldown_until = 0
            self._last_error = None
            self._error_category = ""
            if self._is_extended_cooldown:
                self._is_extended_cooldown = False
                # 不重置 _consecutive_cooldowns：只有 record_success() 才重置。
                # 这样持续失败的端点在冷却到期后如果再次失败，会直接进入
                # 上一次的退避阶级（而非从 0 重新开始），避免 5s→10s→reset 循环。
                logger.info(
                    f"[LLM] endpoint={self.name} progressive cooldown expired, "
                    f"reset to healthy (consecutive_cooldowns={self._consecutive_cooldowns} preserved)"
                )

        return self._healthy

    @property
    def last_error(self) -> str | None:
        """最后一次错误"""
        return self._last_error

    @property
    def error_category(self) -> str:
        """错误分类: auth / quota / structural / transient / unknown"""
        return self._error_category

    @property
    def cooldown_remaining(self) -> int:
        """冷静期剩余秒数"""
        if self._cooldown_until <= 0:
            return 0
        remaining = self._cooldown_until - time.time()
        return max(0, int(remaining))

    @property
    def consecutive_cooldowns(self) -> int:
        """连续进入冷静期的次数"""
        return self._consecutive_cooldowns

    @property
    def is_extended_cooldown(self) -> bool:
        """是否处于渐进升级冷静期"""
        return self._is_extended_cooldown

    def mark_unhealthy(self, error: str, category: str = "", is_local: bool = False):
        """标记为不健康，进入冷静期

        Args:
            error: 错误信息
            category: 错误分类，影响冷静期时长
                - "auth": 认证错误 (60s)
                - "quota": 配额耗尽 (20s)
                - "structural": 结构性/格式错误 (10s)
                - "transient": 超时/连接错误 (5s)
                - "": 默认 (30s)
            is_local: 是否为本地端点（Ollama 等），影响 transient 错误的退避策略

        渐进式冷静期退避：
            连续非结构性错误进入冷静期（中间没有成功请求），冷静期从
            COOLDOWN_ESCALATION_STEPS 按次数递增，上限 60 秒。
            - 结构性错误不计入连续次数（重试不会改变结果）
            - 本地端点 Timeout 不触发渐进升级（超时是推理资源不足）
            - 本地端点 ConnectError 正常参与渐进升级（服务未启动，持续重试无意义）
        """
        was_already_unhealthy = not self._healthy
        self._healthy = False
        self._last_error = error
        self._error_category = category or self._classify_error(error)

        # 累计连续冷静期次数
        # - 只在从健康 → 不健康时递增（同一轮重试中多次 mark_unhealthy 不重复计数）
        # - 结构性错误不累计：每次重试结果相同
        # - 本地端点 Timeout 不累计：超时是推理资源不足，惩罚无意义
        #   但 ConnectError（服务未启动）应参与渐进退避，否则 5s 冷却循环浪费资源
        skip_escalation = self._error_category == "structural" or (
            is_local and self._error_category == "transient" and self._is_timeout_error(error)
        )
        if not skip_escalation and not was_already_unhealthy:
            self._consecutive_cooldowns += 1

        # 渐进式退避：按连续失败次数从对应退避序列取冷静期
        if self._error_category == "quota":
            step_idx = min(
                max(self._consecutive_cooldowns - 1, 0),
                len(COOLDOWN_QUOTA_ESCALATION) - 1,
            )
            cooldown = max(COOLDOWN_QUOTA, COOLDOWN_QUOTA_ESCALATION[step_idx])
            if self._consecutive_cooldowns >= 2:
                self._is_extended_cooldown = True
                logger.warning(
                    f"[LLM] endpoint={self.name} quota progressive cooldown "
                    f"step {step_idx + 1}/{len(COOLDOWN_QUOTA_ESCALATION)} "
                    f"({cooldown}s) after {self._consecutive_cooldowns} "
                    f"consecutive failures"
                )
        elif self._error_category == "auth":
            cooldown = COOLDOWN_AUTH
        elif self._error_category == "structural":
            cooldown = COOLDOWN_STRUCTURAL
        elif self._error_category == "transient":
            _local_timeout = is_local and self._is_timeout_error(error)
            if _local_timeout:
                # 本地端点超时固定短冷静期，不升级（服务在跑但慢）
                cooldown = COOLDOWN_TRANSIENT
            elif self._consecutive_cooldowns >= 2:
                # 远程端点连续失败 → 渐进退避
                step_idx = min(
                    self._consecutive_cooldowns - 1,
                    len(COOLDOWN_ESCALATION_STEPS) - 1,
                )
                cooldown = COOLDOWN_ESCALATION_STEPS[step_idx]
                self._is_extended_cooldown = True
                logger.warning(
                    f"[LLM] endpoint={self.name} progressive cooldown "
                    f"step {step_idx + 1}/{len(COOLDOWN_ESCALATION_STEPS)} "
                    f"({cooldown}s) after {self._consecutive_cooldowns} "
                    f"consecutive failures"
                )
            else:
                cooldown = COOLDOWN_TRANSIENT
        else:
            # unknown 类型：同样应用渐进退避
            if self._consecutive_cooldowns >= 2:
                step_idx = min(
                    self._consecutive_cooldowns - 1,
                    len(COOLDOWN_ESCALATION_STEPS) - 1,
                )
                cooldown = COOLDOWN_ESCALATION_STEPS[step_idx]
                self._is_extended_cooldown = True
            else:
                cooldown = COOLDOWN_DEFAULT

        self._cooldown_until = time.time() + cooldown

    def mark_healthy(self):
        """标记为健康，清除冷静期和连续失败计数"""
        self._healthy = True
        self._last_error = None
        self._cooldown_until = 0
        self._error_category = ""
        self._consecutive_cooldowns = 0
        self._is_extended_cooldown = False

    def record_success(self):
        """记录一次成功请求，重置连续失败计数并恢复健康状态

        在 _try_endpoints 中成功响应后调用。
        如果端点之前处于冷静期（包括扩展冷静期），成功请求证明端点已恢复，
        应完全清除冷静期状态，而不是让它继续被视为不健康。
        """
        was_unhealthy = not self._healthy or self._cooldown_until > 0
        if was_unhealthy or self._consecutive_cooldowns > 0:
            logger.debug(
                f"[LLM] endpoint={self.name} success, "
                f"reset consecutive cooldowns ({self._consecutive_cooldowns} → 0)"
                + (", clearing cooldown (endpoint proved functional)" if was_unhealthy else "")
            )
        self._consecutive_cooldowns = 0
        self._is_extended_cooldown = False
        # 成功请求证明端点可用，清除冷静期（包括扩展冷静期）
        if was_unhealthy:
            self._healthy = True
            self._cooldown_until = 0
            self._last_error = None
            self._error_category = ""

    async def acquire_rate_limit(self):
        """获取 RPM 限流配额，必要时等待。无限流配置时立即返回。"""
        await self._rate_limiter.acquire(endpoint_name=self.name)

    def report_upstream_rate_limit(self, error: str) -> None:
        """上游明确返回 429 后，给同一上游身份设置短暂共享退避。"""
        retry_after = self._parse_retry_after_seconds(error)
        self._rate_limiter.penalize(retry_after or 60.0, endpoint_name=self.name)

    @staticmethod
    def _parse_retry_after_seconds(error: str) -> float | None:
        """从常见 429 文本中提取 retry-after/reset 秒数，缺失时由调用方兜底。"""
        err = error or ""
        patterns = [
            r"retry-after[\"'\s:=]+(\d+(?:\.\d+)?)",
            r"retry_after[\"'\s:=]+(\d+(?:\.\d+)?)",
            r"retry in\s+(\d+(?:\.\d+)?)\s*s",
            r"try again in\s+(\d+(?:\.\d+)?)\s*s",
        ]
        for pattern in patterns:
            match = re.search(pattern, err, flags=re.IGNORECASE)
            if match:
                try:
                    return float(match.group(1))
                except ValueError:
                    return None
        return None

    def reset_cooldown(self):
        """重置冷静期，允许端点立即被重新尝试

        用于全局故障恢复 / "最后防线旁路" 场景：所有端点同时失败后，
        绕过冷静期让所有端点都可被重新尝试（对齐 Portkey 设计）。

        注意：不重置连续失败计数，因为全局故障重置不代表端点真正恢复。
        如果端点确实有问题，下次请求会再次 mark_unhealthy。
        """
        if self._cooldown_until > 0 or self._is_extended_cooldown or not self._healthy:
            self._cooldown_until = 0
            self._is_extended_cooldown = False
            self._healthy = True
            self._last_error = None
            self._error_category = ""

    def shorten_cooldown(self, seconds: int):
        """缩短冷静期到指定秒数（如果当前冷静期更长的话）

        Args:
            seconds: 新的冷静期秒数（从现在开始计算）

        注意：如果缩短了渐进退避冷静期，必须同步清除 _is_extended_cooldown，
        否则缩短后的冷静期到期时 is_healthy 会误以为完整退避已完成，
        错误重置 _consecutive_cooldowns，导致渐进退避永远无法升级。
        """
        new_until = time.time() + seconds
        if self._cooldown_until > new_until:
            if self._is_extended_cooldown:
                self._is_extended_cooldown = False
            self._cooldown_until = new_until

    @staticmethod
    def _is_timeout_error(error: str) -> bool:
        """判断是否为超时错误（区别于连接拒绝等其他 transient 错误）"""
        err = error.lower()
        return any(kw in err for kw in ["timeout", "timed out"])

    @staticmethod
    @staticmethod
    def _classify_error(error: str) -> str:
        """根据错误信息自动分类（委派给 llm.error_types 的唯一实现）。"""
        from ..error_types import classify_error_text

        return classify_error_text(error)

    @abstractmethod
    async def chat(self, request: LLMRequest) -> LLMResponse:
        """
        发送聊天请求

        Args:
            request: 统一请求格式

        Returns:
            统一响应格式
        """
        pass

    @abstractmethod
    def chat_stream(self, request: LLMRequest) -> AsyncIterator[dict]:
        """
        流式聊天请求

        声明为普通 def + AsyncIterator 返回注解（而非 async def）：子类以
        async generator（async def + yield）实现，调用方直接 async for 消费。
        若声明为 async def，基类调用类型将是 Coroutine[..., AsyncIterator]，
        async for 会报缺少 __aiter__（client.py 876/942/973 三处）。

        Args:
            request: 统一请求格式

        Yields:
            流式事件
        """
        pass

    async def health_check(self, dry_run: bool = False) -> bool:
        """
        健康检查

        默认实现：发送一个简单请求测试连接

        Args:
            dry_run: 如果为 True，只测试连通性，不修改 provider 的健康/冷静期状态。
                     适用于桌面端手动检测，避免干扰正在进行的 Agent 调用。
        """
        try:
            from ..types import Message

            request = LLMRequest(
                messages=[Message(role="user", content="Hi")],
                max_tokens=10,
            )
            response = await self.chat(request)
            if response.usage.output_tokens > 0 and not response.content:
                error = (
                    "Endpoint returned output tokens but no visible content. "
                    "The API proxy may be stripping model output."
                )
                if dry_run:
                    raise RuntimeError(error)
                self.mark_unhealthy(error, category="structural")
                return False
            if not dry_run:
                self.mark_healthy()
            return True
        except Exception as e:
            if dry_run:
                # dry_run 模式：不修改状态，抛出异常让调用方获取错误详情
                raise
            else:
                # 正常模式：标记不健康，返回 False（保持原始行为）
                self.mark_unhealthy(str(e))
                return False

    @property
    def supports_tools(self) -> bool:
        """是否支持工具调用"""
        return self.config.has_capability("tools")

    @property
    def supports_vision(self) -> bool:
        """是否支持图片"""
        return self.config.has_capability("vision")

    @property
    def supports_video(self) -> bool:
        """是否支持视频"""
        return self.config.has_capability("video")

    @property
    def supports_thinking(self) -> bool:
        """是否支持思考模式"""
        return self.config.has_capability("thinking")

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} name={self.name} model={self.model}>"


# ---------------------------------------------------------------------------
# Shared provider HTTP helpers
# ---------------------------------------------------------------------------


def is_local_endpoint_url(base_url: str) -> bool:
    """Return True for loopback / RFC1918 / link-local endpoints."""
    from .proxy_utils import should_bypass_proxy

    url = (base_url or "").lower()
    if any(host in url for host in ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")):
        return True
    return should_bypass_proxy(base_url)


async def ensure_provider_http_client(
    provider,
    *,
    attach_x_api_key: bool = False,
    local_timeout_bump: bool = False,
):
    """Get or create an event-loop-aware httpx.AsyncClient for a provider.

    Centralizes loop-change recreation, proxy/transport setup, redirect auth
    re-attachment and (optionally) local-endpoint timeout inflation.
    """
    import asyncio

    import httpx

    from .proxy_utils import (
        build_httpx_timeout,
        get_httpx_transport,
        get_proxy_config,
        should_bypass_proxy,
    )

    try:
        current_loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        current_loop_id = None

    client = getattr(provider, "_client", None)
    need_recreate = (
        client is None
        or client.is_closed
        or getattr(provider, "_client_loop_id", None) != current_loop_id
    )
    if not need_recreate:
        return client

    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except Exception:
            pass

    proxy = get_proxy_config()
    transport = get_httpx_transport()
    is_local = is_local_endpoint_url(provider.base_url)

    timeout_value = provider.config.timeout
    if local_timeout_bump and is_local:
        base_timeout = build_httpx_timeout(timeout_value, default=60.0)
        current_read = base_timeout.read if isinstance(base_timeout, httpx.Timeout) else 60.0
        # read 为 None 表示读超时已禁用 (配置显式 none/null) — 无需抬升
        if current_read is not None and current_read < 300.0:
            timeout_value = {"read": 300.0, "connect": 30.0, "write": 30.0, "pool": 30.0}
            logger.info(
                f"[{provider.__class__.__name__}] Local endpoint '{provider.name}': "
                f"auto-increased read timeout from {current_read}s to 300s"
            )

    api_key_for_hook = (provider.api_key or "").strip()
    if not api_key_for_hook and is_local:
        api_key_for_hook = "local"

    async def _ensure_auth_on_redirect(request: httpx.Request):
        if api_key_for_hook and "Authorization" not in request.headers:
            request.headers["Authorization"] = f"Bearer {api_key_for_hook}"
            if attach_x_api_key:
                request.headers["x-api-key"] = api_key_for_hook

    client_kwargs: dict[str, Any] = {
        "timeout": build_httpx_timeout(timeout_value, default=60.0),
        "follow_redirects": True,
        "trust_env": False,
        "event_hooks": {"request": [_ensure_auth_on_redirect]},
    }
    if proxy and not should_bypass_proxy(provider.base_url):
        client_kwargs["proxy"] = proxy
        logger.debug(f"[{provider.__class__.__name__}] Using proxy: {proxy}")
    if transport:
        client_kwargs["transport"] = transport

    provider._client = httpx.AsyncClient(**client_kwargs)
    provider._client_loop_id = current_loop_id
    return provider._client


# ---------------------------------------------------------------------------
# Shared upstream error helpers (moved from openai.py)
# ---------------------------------------------------------------------------
def _is_stream_only_error(error: str) -> bool:
    """检测错误是否表明端点仅支持流式请求（stream-only relay/中转站）。"""
    err_lower = error.lower()
    return (
        "stream must be set to true" in err_lower
        or "stream is required" in err_lower
        or ("text/event-stream" in err_lower and "invalid json" in err_lower)
    )


def _is_empty_response_error(error: str) -> bool:
    """检测错误是否为非流式空响应（可能流式模式能正常返回内容）。

    仅匹配 _chat_non_stream 产生的 "choices/output 为空" 错误，
    不匹配流式路径的空响应错误。
    """
    err_lower = error.lower()
    if "stream" in err_lower:
        return False
    return "empty response" in err_lower or "no choices" in err_lower or "no output" in err_lower


def _humanize_upstream_error(status: int, body: str) -> str:
    """把云端 LLM 的英文错误转成对小白用户更友好的中文摘要。

    原始 body 仍会通过 logger.error 留档以便排查；这里只控制传播给用户那条
    LLMError 的 message。完全找不到匹配时回退到一个通用 HTTP 提示。

    例外：如果是 stream-only relay（"stream must be set to true" 等），
    必须保留原文，以便 chat() 的 except 分支识别后自动切到流式重试。
    """
    if _is_stream_only_error(body or ""):
        return body or f"API error ({status})"
    body_l = (body or "").lower()

    # 内容安全审核（DashScope DataInspectionFailed / OpenAI moderation /
    # 国内云模型绿网拦截等）。返回字符串中必须保留 data_inspection_failed
    # 关键字，下游 errors.classify_error / reasoning_engine 方案 D /
    # 前端 chatHelpers.classifyError 共同依赖此关键字判定 content_filter。
    if (
        "data_inspection" in body_l
        or "datainspectionfailed" in body_l
        or "inappropriate content" in body_l
        or "content_filter" in body_l
    ):
        return (
            f"云端模型的内容安全审核未通过 (HTTP {status}, data_inspection_failed)。"
            "请尝试换一种表述、清空对话上下文，或切换到对内容审核更宽松的模型端点。"
        )

    if "invalidparameter" in body_l and (
        "url" in body_l or "image" in body_l or "vision" in body_l
    ):
        return "云端模型未能访问到您发送的图片（图片需可公网访问或采用内嵌方式），请稍后重试或更换更小的图片"
    if "appidnoautherror" in body_l or 'code":11200' in body_l or 'code":"11200' in body_l:
        return (
            "讯飞模型授权或额度异常 (xfyun_auth_or_quota, AppIdNoAuthError/code 11200)。"
            "请检查 Coding Plan 订阅、模型权限和当日用量。"
        )
    if status == 401 or "authenticationerror" in body_l or "invalid api key" in body_l:
        return "API Key 无效或已过期，请到设置中心检查模型端点凭据"
    if status == 429 or "rate limit" in body_l:
        return "调用频率已超过上游限制，请稍后再试"
    if (
        status == 402
        or "insufficientquota" in body_l
        or "insufficient_quota" in body_l
        or "balance" in body_l
    ):
        return "云端账户余额不足或额度已用尽 (quota_exhausted)，请充值后再继续使用"
    if status == 408 or "timeout" in body_l:
        return "云端响应超时，请稍后重试或换个模型"
    if status == 404 or "modelnotfound" in body_l or "model not found" in body_l:
        return "目标模型不存在或当前账号无权限调用该模型"
    if status >= 500:
        return f"云端服务暂时不可用 (HTTP {status})，请稍后重试"
    return f"云端模型调用失败 (HTTP {status})"


def raise_provider_http_error(
    status_code: int,
    body: str,
    headers: dict | None = None,
    *,
    humanize=None,
) -> None:
    """Raise the unified LLM error type for an HTTP >= 400 provider response."""
    from ..retry import parse_retry_after
    from ..types import AuthenticationError, LLMError, RateLimitError

    body = (body or "")[:2000]
    message = humanize(status_code, body) if callable(humanize) else ""
    if status_code == 401:
        raise AuthenticationError(
            message or f"Authentication failed: {body}",
            status_code=401,
            raw_body=body,
        )
    if status_code == 429:
        retry_after = parse_retry_after(headers or {})
        raw_body = f"{body}\nretry-after: {retry_after}" if retry_after is not None else body
        raise RateLimitError(
            message or f"Rate limit exceeded: {body}",
            status_code=429,
            raw_body=raw_body,
        )
    raise LLMError(
        message or f"API error ({status_code}): {body}",
        status_code=status_code,
        raw_body=body,
    )
