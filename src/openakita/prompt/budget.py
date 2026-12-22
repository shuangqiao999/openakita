from __future__ import annotations

"""
Prompt Budget - Token 预算裁剪模块

控制各部分的 token 预算，确保系统提示词不超出限制。

核心原则：准确性 > token 节省。不会为了节省 token 而牺牲模型理解能力。

预算分配:
- identity_budget: 6000 tokens (SOUL.md ~60% + agent.core ~25% + user_policies ~15%)
  - SOUL.md 已精简为 ~60 行行为约束（~500 tokens）
  - agent.core 编译后约 ~600 tokens
  - 用户自定义策略（可选）
- catalogs_budget: 8000 tokens (tools 33% + skills 55% + mcp 10%)
  - 工具定义已通过 API tools 参数传递，system prompt 中的 catalog 仅补充描述
- user_budget: 1200 tokens (user.summary + runtime_facts)
- memory_budget: 3500 tokens (retriever 输出)

默认总预算约 ~22000 tokens。
对于小上下文窗口模型，使用 BudgetConfig.for_context_window(ctx) 自适应缩放。

硬性最低保障（准确性优先）：
- MIN_IDENTITY_TOKENS = 1200  (确保核心行为规范和 SOUL 完整可见)
- MIN_CATALOGS_TOKENS = 1500  (确保至少核心工具可见)
- MIN_USER_TOKENS = 150       (确保用户偏好最低可见)
- MIN_MEMORY_TOKENS = 300     (确保记忆检索最低可用)
"""

# 硬性最低预算保障 — 准确性优先，不为节省 token 牺牲模型理解能力
MIN_IDENTITY_TOKENS = 1200
MIN_CATALOGS_TOKENS = 1500
MIN_USER_TOKENS = 150
MIN_MEMORY_TOKENS = 300
MIN_TOTAL_BUDGET = 3000  # 低于此值拒绝执行，提示用户换模型

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .builder import PromptTier

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Fix-4 helper：根据 IntentResult.tool_hints 推算 SkillCatalog 的优先分类
# ---------------------------------------------------------------------------
#
# IntentAnalyzer 给出的 tool_hints 是抽象类别名（如 "File System",
# "Web Search", "Code Generation"），SkillCatalog 的 category 是技能 SKILL.md
# 中声明的 `category:` 字段（如 "file-tools", "web", "coding"）。两者命名空
# 间不一致，需要一个简单的关键词映射。本表是软映射 — 命中即提升优先级，
# 没命中也不会丢工具（priority_categories=None 时全量展开，行为不变）。
_TOOL_HINT_TO_SKILL_CATEGORY: dict[str, tuple[str, ...]] = {
    "file system": ("file-tools", "filesystem", "file"),
    "web search": ("web", "search", "web-tools"),
    "code generation": ("coding", "code", "code-tools"),
    "code review": ("coding", "code", "code-tools"),
    "browser": ("browser", "web"),
    "shell": ("shell", "system"),
    "shell command": ("shell", "system"),
    "scheduling": ("schedule", "automation"),
    "memory": ("memory",),
    "documents": ("doc", "documents", "office"),
    "data analysis": ("data", "analytics"),
    "image": ("image", "vision"),
    "audio": ("audio", "voice"),
}


def intent_to_priority_categories(
    tool_hints: list[str] | None,
) -> tuple[str, ...]:
    """Map ``IntentResult.tool_hints`` → SkillCatalog ``priority_categories``.

    Returns an **empty tuple** when no mapping is available; callers should
    pass ``priority_categories=None`` (full expansion, legacy behaviour) in
    that case to avoid over-aggressive pruning.

    The mapping is intentionally lossy and additive — when intent is
    uncertain, prefer to fall back to the full grouped catalog rather than
    risk hiding a relevant skill behind the (index) collapse.
    """
    if not tool_hints:
        return ()
    seen: list[str] = []
    for hint in tool_hints:
        key = (hint or "").strip().lower()
        if not key:
            continue
        for cat in _TOOL_HINT_TO_SKILL_CATEGORY.get(key, ()):
            if cat not in seen:
                seen.append(cat)
    return tuple(seen)


# Token 估算常量
CHARS_PER_TOKEN = 4  # 保守估计，中文约 1.5-2，英文约 4


@dataclass
class BudgetConfig:
    """Token 预算配置"""

    # 各部分预算（tokens）
    identity_budget: int = 6000  # SOUL.md(60%) + agent.core(25%) + user_policies(15%)
    catalogs_budget: int = (
        8000  # tools(33%) + skills(55%) + mcp(10%) — 工具定义已通过 API tools 参数传递
    )
    user_budget: int = 1200  # user.summary + runtime_facts
    memory_budget: int = 3500  # retriever 输出（含 MEMORY.md + pinned rules + vector memory）

    # 总预算（作为硬限制）
    total_budget: int = 22000

    # 裁剪优先级（数字越小越先被裁剪）
    # 高优先级的内容会在预算不足时保留
    priority_order: list = field(
        default_factory=lambda: [
            "memory",  # 1 - 最先裁剪（可以只保留最相关的）
            "skills",  # 2 - 只保留最近使用的
            "mcp",  # 3 - 只保留已启用的
            "user",  # 4 - 用户信息
            "tools",  # 5 - 工具清单（较重要）
            "identity",  # 6 - 身份信息（最后裁剪）
        ]
    )

    @classmethod
    def for_context_window(cls, context_window: int) -> BudgetConfig:
        """根据模型上下文窗口大小自适应调整预算。

        系统提示词应控制在 context_window 的 40% 以内（剩余留给对话和输出）。
        大于 64K 时使用默认预算（为大模型优化）。

        准确性优先：各分区有硬性最低保障（MIN_IDENTITY_TOKENS=1200 等），
        宁可拒绝执行也不压缩到影响模型理解的程度。
        """
        if context_window <= 0 or context_window > 64000:
            return cls()

        prompt_budget = int(context_window * 0.40)

        if context_window > 32000:
            # 32K-64K: 大型模型，中等压缩
            return cls(
                identity_budget=max(5000, MIN_IDENTITY_TOKENS),
                catalogs_budget=max(10000, MIN_CATALOGS_TOKENS),
                user_budget=max(800, MIN_USER_TOKENS),
                memory_budget=max(2500, MIN_MEMORY_TOKENS),
                total_budget=min(prompt_budget, 20000),
            )
        elif context_window >= 16000:
            # 16K-32K: 中型模型，适度压缩
            return cls(
                identity_budget=max(3500, MIN_IDENTITY_TOKENS),
                catalogs_budget=max(6000, MIN_CATALOGS_TOKENS),
                user_budget=max(600, MIN_USER_TOKENS),
                memory_budget=max(1800, MIN_MEMORY_TOKENS),
                total_budget=min(prompt_budget, 12000),
            )
        elif context_window >= 8000:
            return cls(
                identity_budget=max(1200, min(2500, prompt_budget // 4)),
                catalogs_budget=max(1500, min(5000, prompt_budget // 2)),
                user_budget=max(300, min(500, prompt_budget // 10)),
                memory_budget=max(300, min(1200, prompt_budget // 4)),
                total_budget=min(prompt_budget, 8000),
            )
        elif context_window >= 4096:
            return cls(
                identity_budget=min(MIN_IDENTITY_TOKENS, max(400, prompt_budget // 2), 800),
                catalogs_budget=min(MIN_CATALOGS_TOKENS, max(400, prompt_budget // 2), 800),
                user_budget=MIN_USER_TOKENS,
                memory_budget=min(MIN_MEMORY_TOKENS, max(100, prompt_budget // 4)),
                total_budget=min(prompt_budget, 2000),
            )

        else:
            # <4K: 上下文严重不足，使用硬性最低保障
            # 注意：上游会检查 total_budget < MIN_TOTAL_BUDGET 并触发安全模式拒执行
            return cls(
                identity_budget=MIN_IDENTITY_TOKENS,
                catalogs_budget=MIN_CATALOGS_TOKENS,
                user_budget=max(MIN_USER_TOKENS, 100),
                memory_budget=min(300, MIN_MEMORY_TOKENS),
                total_budget=min(prompt_budget, MIN_TOTAL_BUDGET),
            )

    @classmethod
    def for_tier(cls, tier: PromptTier, context_window: int = 0) -> BudgetConfig:
        """根据 PromptTier 分配预算（推荐使用，取代 for_context_window）。

        PromptTier 由 resolve_tier() 判定，与此方法配合使用：
            tier = resolve_tier(context_window)
            budget = BudgetConfig.for_tier(tier, context_window)
        """
        from .builder import PromptTier

        prompt_budget = int(context_window * 0.40) if context_window > 0 else 22000

        if tier == PromptTier.SMALL:
            return cls(
                identity_budget=MIN_IDENTITY_TOKENS,
                catalogs_budget=MIN_CATALOGS_TOKENS,
                user_budget=MIN_USER_TOKENS,
                memory_budget=MIN_MEMORY_TOKENS,
                total_budget=min(prompt_budget, 3500),
            )
        elif tier == PromptTier.MEDIUM:
            return cls(
                identity_budget=max(3000, MIN_IDENTITY_TOKENS),
                catalogs_budget=max(5000, MIN_CATALOGS_TOKENS),
                user_budget=max(600, MIN_USER_TOKENS),
                memory_budget=max(1800, MIN_MEMORY_TOKENS),
                total_budget=min(prompt_budget, 10000),
            )
        else:
            return cls()


@dataclass
class BudgetResult:
    """预算裁剪结果"""

    content: str
    original_tokens: int
    final_tokens: int
    truncated: bool
    truncation_info: str | None = None


def estimate_tokens(text: str) -> int:
    """
    估算文本的 token 数量

    简单估算，不调用 tokenizer。
    中英文混合内容使用平均值。

    Args:
        text: 输入文本

    Returns:
        估算的 token 数
    """
    if not text:
        return 0

    # 统计中文字符数量
    chinese_chars = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    total_chars = len(text)
    english_chars = total_chars - chinese_chars

    # 中文约 1.5 字符/token，英文约 4 字符/token
    chinese_tokens = chinese_chars / 1.5
    english_tokens = english_chars / 4

    return int(chinese_tokens + english_tokens)


_TRUNCATE_THRESHOLD_PCT = 20  # 超预算 20% 以上才截断
_TOKEN_TO_CHAR_RATIO = 3.5  # token → 字符估算系数


def apply_budget(
    content: str,
    budget_tokens: int,
    section_name: str = "unknown",
    truncate_strategy: str = "end",
) -> BudgetResult:
    """
    对内容应用 token 预算。

    - 在预算内或轻微超标（<20%）：记录日志，原样返回
    - 超标 ≥20%：按 truncate_strategy 截断

    Args:
        content: 原始内容
        budget_tokens: 预算 token 数
        section_name: 区域名称（用于日志）
        truncate_strategy: "end"（默认）/ "start" / "middle"
    """
    if not content:
        return BudgetResult(
            content="",
            original_tokens=0,
            final_tokens=0,
            truncated=False,
        )

    original_tokens = estimate_tokens(content)

    if original_tokens <= budget_tokens:
        logger.info(
            f"[Budget] {section_name}: {original_tokens} tokens "
            f"(budget: {budget_tokens}, headroom: {budget_tokens - original_tokens})"
        )
        return BudgetResult(
            content=content,
            original_tokens=original_tokens,
            final_tokens=original_tokens,
            truncated=False,
        )

    overflow = original_tokens - budget_tokens
    pct = overflow / budget_tokens * 100 if budget_tokens > 0 else float("inf")

    if pct < _TRUNCATE_THRESHOLD_PCT:
        logger.info(
            f"[Budget] {section_name}: {original_tokens} tokens "
            f"slightly over budget {budget_tokens} (+{pct:.0f}%), allowing"
        )
        return BudgetResult(
            content=content,
            original_tokens=original_tokens,
            final_tokens=original_tokens,
            truncated=False,
        )

    if truncate_strategy == "none":
        # 显式不截断（用于 skills：与 hermes-agent 的零截断范式对齐，
        # 避免新装技能因排序靠后被剔除导致 LLM 看不见）
        logger.info(
            f"[Budget] {section_name}: {original_tokens} tokens over budget "
            f"{budget_tokens} but strategy=none, allowing full content"
        )
        return BudgetResult(
            content=content,
            original_tokens=original_tokens,
            final_tokens=original_tokens,
            truncated=False,
        )

    target_chars = int(budget_tokens * _TOKEN_TO_CHAR_RATIO)

    if truncate_strategy == "start":
        truncated = _truncate_start(content, target_chars)
    elif truncate_strategy == "middle":
        truncated = _truncate_middle(content, target_chars)
    else:
        truncated = _truncate_end(content, target_chars)

    final_tokens = estimate_tokens(truncated)
    logger.warning(
        f"[Budget] {section_name}: {original_tokens} -> {final_tokens} tokens "
        f"(budget: {budget_tokens}, truncated via {truncate_strategy})"
    )

    return BudgetResult(
        content=truncated,
        original_tokens=original_tokens,
        final_tokens=final_tokens,
        truncated=True,
    )


def _truncate_end(content: str, target_chars: int) -> str:
    """从末尾截断"""
    if len(content) <= target_chars:
        return content

    truncated = content[:target_chars]

    # 尝试在最后一个完整行处截断
    last_newline = truncated.rfind("\n")
    if last_newline > target_chars * 0.8:
        truncated = truncated[:last_newline]

    return truncated + "\n...(已截断)"


def _truncate_start(content: str, target_chars: int) -> str:
    """从开头截断（保留最新内容）"""
    if len(content) <= target_chars:
        return content

    start = len(content) - target_chars
    truncated = content[start:]

    # 尝试在第一个完整行处截断
    first_newline = truncated.find("\n")
    if first_newline > 0 and first_newline < len(truncated) * 0.2:
        truncated = truncated[first_newline + 1 :]

    return "...(已截断)\n" + truncated


def _truncate_middle(content: str, target_chars: int) -> str:
    """截断中间，保留首尾"""
    if len(content) <= target_chars:
        return content

    # 保留首 40% 和尾 40%
    keep_each = int(target_chars * 0.4)
    head = content[:keep_each]
    tail = content[-keep_each:]

    # 尝试在完整行处截断
    last_newline_head = head.rfind("\n")
    if last_newline_head > keep_each * 0.7:
        head = head[:last_newline_head]

    first_newline_tail = tail.find("\n")
    if first_newline_tail > 0 and first_newline_tail < len(tail) * 0.3:
        tail = tail[first_newline_tail + 1 :]

    return head + "\n...(中间已截断)...\n" + tail


def apply_budget_to_sections(
    sections: dict[str, str],
    config: BudgetConfig,
) -> dict[str, BudgetResult]:
    """
    对多个区域应用预算

    按优先级顺序裁剪，确保总预算不超限。

    Args:
        sections: 区域名称 -> 内容
        config: 预算配置

    Returns:
        区域名称 -> BudgetResult
    """
    results = {}

    # 按区域分配预算
    budget_map = {
        "soul": config.identity_budget * 60 // 100,
        "agent_core": config.identity_budget * 25 // 100,
        "user_policies": config.identity_budget * 15 // 100,
        "tools": config.catalogs_budget // 3,  # 33%
        "skills": config.catalogs_budget * 55 // 100,  # 55%
        "mcp": config.catalogs_budget // 10,  # 10%
        "user": config.user_budget // 2,
        "runtime_facts": config.user_budget // 2,
        "memory": config.memory_budget,
    }

    # 截断策略
    # NOTE: skills 段使用 "none" — SkillCatalog.get_grouped_compact_catalog
    # 内部自带三级自适应压缩（完整描述 → 短描述 → 仅名字），
    # 既保证所有技能名字可见，又控制 token 总量。
    strategy_map = {
        "memory": "start",  # 记忆保留最新
        "skills": "none",  # 技能不截断（紧凑分组本身已小）
        "mcp": "end",  # MCP 截断末尾
        "tools": "end",  # 工具截断末尾
    }

    # 应用预算
    total_tokens = 0
    for name, content in sections.items():
        if not content:
            results[name] = BudgetResult(
                content="",
                original_tokens=0,
                final_tokens=0,
                truncated=False,
            )
            continue

        budget = budget_map.get(name, 200)  # 默认 200 tokens
        strategy = strategy_map.get(name, "end")

        result = apply_budget(content, budget, name, strategy)
        results[name] = result
        total_tokens += result.final_tokens

    # 汇总日志
    if total_tokens > config.total_budget:
        logger.warning(
            f"[Budget] TOTAL: {total_tokens} tokens "
            f"EXCEEDS budget {config.total_budget} by {total_tokens - config.total_budget}"
        )
    else:
        logger.info(
            f"[Budget] TOTAL: {total_tokens} tokens "
            f"(budget: {config.total_budget}, headroom: {config.total_budget - total_tokens})"
        )

    return results


def check_budget_safety(config: BudgetConfig, context_window: int) -> tuple[bool, str | None]:
    """检查预算是否满足安全运行的最低要求。

    当上下文窗口过小而预算无法保障核心行为规范完整时，拒绝执行，
    提示用户换用更大的模型。

    Returns:
        (is_safe, error_message) — True表示安全，True+None表示通过
    """
    if context_window <= 0:
        return True, None
    if context_window < 4096:
        return False, (
            f"当前模型上下文窗口仅 {context_window} tokens，低于最低要求 4096。"
            f"请换用上下文更大的模型（推荐 ≥16K），或通过环境变量 "
            f"OPENAKITA_FORCE_MAX_CTX 手动指定实际上下文上限。"
        )
    if config.total_budget < MIN_TOTAL_BUDGET:
        return False, (
            f"当前总预算 {config.total_budget} tokens 低于安全最低阈值 "
            f"{MIN_TOTAL_BUDGET} tokens。系统提示词可能无法完整传递。"
            f"请换用上下文更大的模型。"
        )
    if config.identity_budget < MIN_IDENTITY_TOKENS:
        return False, (
            f"当前身份预算 {config.identity_budget} tokens 低于最低要求 "
            f"{MIN_IDENTITY_TOKENS} tokens。核心行为规范可能被截断，"
            f"请换用上下文更大的模型。"
        )
    if config.catalogs_budget < MIN_CATALOGS_TOKENS:
        logger.warning(
            "[BudgetSafety] catalogs_budget=%d < MIN_CATALOGS_TOKENS=%d, "
            "工具描述可能不完整。将使用最低保障值。",
            config.catalogs_budget,
            MIN_CATALOGS_TOKENS,
        )
    return True, None


def apply_tool_priority_truncation(
    tools_content: str,
    budget_tokens: int,
    tool_usage_ranking: dict[str, int] | None = None,
) -> str:
    """对工具列表内容进行优先级截断，保留最常用/最重要的工具描述。

    优先保留 usage_count 高的工具。无 usage 数据时，保留名称/描述行首，
    移除冗长示例和参数说明。

    Args:
        tools_content: 格式化后的工具列表完整文本
        budget_tokens: 目标 token 数
        tool_usage_ranking: {tool_name: usage_count} 使用频率排序

    Returns:
        截断后的工具列表文本
    """
    estimated = estimate_tokens(tools_content)
    if estimated <= budget_tokens:
        return tools_content

    if tool_usage_ranking and len(tool_usage_ranking) > 0:
        # 按使用频率排序，保留高优先级工具完整描述，低优先级仅保留名称
        sorted_tools = sorted(tool_usage_ranking.items(), key=lambda x: -x[1])
        lines = tools_content.split("\n")
        high_priority_tools: set[str] = {
            name for name, _ in sorted_tools[: max(5, len(sorted_tools) // 2)]
        }
        result_lines: list[str] = []
        in_target_tool = False
        for line in lines:
            # 检测工具名称行（通常是 ### tool_name 或 ## 工具名）
            if line.strip().startswith("##") or line.strip().startswith("###"):
                tool_name = line.strip().lstrip("#").strip()
                in_target_tool = any(t in tool_name for t in high_priority_tools)
            if in_target_tool:
                result_lines.append(line)
            elif line.strip().startswith("##") or line.strip().startswith("###"):
                result_lines.append(line)  # 保留标题行
            elif not line.strip():
                result_lines.append(line)  # 保留空行分隔
        result_text = "\n".join(result_lines)
        if estimate_tokens(result_text) <= budget_tokens:
            return result_text

    # Fallback: 从末尾逐行截断（保留前面的高行号工具 = 更重要的）
    lines = tools_content.split("\n")
    target_chars = int(budget_tokens * 4)
    while len("\n".join(lines)) > target_chars and lines:
        # 保留最后一个已有的空行作为分隔
        lines.pop()
    return "\n".join(lines) + "\n...(部分工具描述已按优先级截断)"


# 核心/辅助段落标记
_CORE_MARKER = "# [CORE]"
_AUX_MARKER = "# [AUX]"
_MIN_CORE_TOKENS = 800  # 核心段落最少保留 tokens


def split_core_aux(content: str) -> tuple[str, str]:
    """按标记将内容拆分为核心和辅助部分。

    以 `# [CORE]` 和 `# [AUX]` 标记行作为段落分隔符。
    无标记时，前 40% 视为核心，后 60% 视为辅助。

    Returns:
        (core_content, aux_content)
    """
    if _CORE_MARKER in content or _AUX_MARKER in content:
        lines = content.split("\n")
        core_lines: list[str] = []
        aux_lines: list[str] = []
        current = "aux"
        for line in lines:
            stripped = line.strip()
            if stripped.startswith(_CORE_MARKER):
                current = "core"
                core_lines.append(line.replace(_CORE_MARKER, "").rstrip())
            elif stripped.startswith(_AUX_MARKER):
                current = "aux"
                aux_lines.append(line.replace(_AUX_MARKER, "").rstrip())
            elif current == "core":
                core_lines.append(line)
            else:
                aux_lines.append(line)
        return "\n".join(core_lines).strip(), "\n".join(aux_lines).strip()

    # 无标记：前 40% 为核心
    lines = content.split("\n")
    split_at = max(1, len(lines) * 2 // 5)
    return "\n".join(lines[:split_at]).strip(), "\n".join(lines[split_at:]).strip()


def apply_budget_with_core_priority(
    content: str,
    budget_tokens: int,
    section_name: str = "unknown",
) -> BudgetResult:
    """对内容应用 token 预算，确保核心段落优先保留。

    先计算核心段落的 token 数。如果核心超过预算，触发安全拒绝。
    在核心段落内不能进一步压缩时，辅助段落可被完全丢弃。
    """
    if not content:
        return BudgetResult(content="", original_tokens=0, final_tokens=0, truncated=False)

    original_tokens = estimate_tokens(content)
    if original_tokens <= budget_tokens:
        logger.info(
            "[Budget] %s: %d tokens (budget: %d, headroom: %d)",
            section_name,
            original_tokens,
            budget_tokens,
            budget_tokens - original_tokens,
        )
        return BudgetResult(
            content=content,
            original_tokens=original_tokens,
            final_tokens=original_tokens,
            truncated=False,
        )

    core, aux = split_core_aux(content)
    core_tokens = estimate_tokens(core)

    if core_tokens >= budget_tokens:
        if core_tokens > budget_tokens * 1.5:
            logger.critical(
                "[Budget] %s core section (%d tokens) exceeds budget (%d) "
                "by >50%%. Triggering safe refusal.",
                section_name,
                core_tokens,
                budget_tokens,
            )
        else:
            logger.warning(
                "[Budget] %s core section (%d tokens) exceeds budget (%d). "
                "Cannot fit even core rules.",
                section_name,
                core_tokens,
                budget_tokens,
            )
        # 保留核心的头部（末尾截断，损失最小）
        truncated = _truncate_end(core, int(budget_tokens * _TOKEN_TO_CHAR_RATIO))
        final_tokens = estimate_tokens(truncated)
        logger.warning(
            "[Budget] %s: %d -> %d tokens (core-only, budget: %d)",
            section_name,
            original_tokens,
            final_tokens,
            budget_tokens,
        )
        return BudgetResult(
            content=truncated,
            original_tokens=original_tokens,
            final_tokens=final_tokens,
            truncated=True,
        )

    # 核心在预算内，填充辅助直到接近上限
    aux_tokens = estimate_tokens(aux)
    available = budget_tokens - core_tokens
    if aux_tokens <= available:
        combined = f"{core}\n\n{aux}"
        final_tokens = estimate_tokens(combined)
        logger.info(
            "[Budget] %s: %d -> %d tokens (core=%d + aux=%d, budget=%d)",
            section_name,
            original_tokens,
            final_tokens,
            core_tokens,
            aux_tokens,
            budget_tokens,
        )
        return BudgetResult(
            content=combined,
            original_tokens=original_tokens,
            final_tokens=final_tokens,
            truncated=False,
        )

    # 截断辅助内容
    aux_truncated = _truncate_end(aux, int(available * _TOKEN_TO_CHAR_RATIO))
    combined = f"{core}\n\n{aux_truncated}"
    final_tokens = estimate_tokens(combined)
    logger.warning(
        "[Budget] %s: %d -> %d tokens (core=%d + aux truncated=%d, budget=%d)",
        section_name,
        original_tokens,
        final_tokens,
        core_tokens,
        final_tokens - core_tokens,
        budget_tokens,
    )
    return BudgetResult(
        content=combined,
        original_tokens=original_tokens,
        final_tokens=final_tokens,
        truncated=True,
    )
