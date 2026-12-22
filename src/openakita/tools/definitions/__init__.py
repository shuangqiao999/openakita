"""
系统工具定义模块

将工具定义从 agent.py 抽离出来，按类别组织。
每个文件定义一类工具，最后统一导出。

遵循 tool-definition-spec.md 规范（定义是 Python dict 列表，不是 JSON 文件）。

结构：
- base.py             # 基础类型、验证器、ToolBuilder / build_detail 构建器
- filesystem.py       # File System 工具
- skills.py           # Skills 工具
- skill_store.py      # Skill Store 工具（hub_enabled 时加载）
- memory.py           # Memory 工具
- knowledge.py        # Knowledge Base 工具
- browser.py          # Browser 工具（基于 Playwright）
- scheduled.py        # Scheduled Tasks 工具
- im_channel.py       # IM Channel 工具
- system.py           # System 工具
- powershell.py       # PowerShell 工具
- profile.py          # User Profile 工具
- mcp.py              # MCP 工具
- plan.py             # Todo & Plan 工具
- web_search.py       # Web Search 工具
- web_fetch.py        # Web Fetch 工具
- batch_web_fetch.py  # Batch Web Fetch 工具
- search.py           # Search 工具
- code_quality.py     # Code Quality 工具
- mode.py             # Mode 工具
- notebook.py         # Notebook 工具
- config.py           # Config 工具（统一配置管理）
- persona.py          # Persona 工具
- sticker.py          # Sticker 工具
- agent.py            # Agent 委托工具
- agent_hub.py        # Agent Hub 工具（hub_enabled 时加载）
- agent_package.py    # Agent Package 工具
- org_setup.py        # Org Setup 工具
- plugins.py          # Plugin 管理工具
- opencli.py          # OpenCLI 工具
- cli_anything.py     # CLI Anything 工具
- lsp.py              # LSP 工具
- sleep.py            # Sleep 工具
- structured_output.py # Structured Output 工具
- tool_search.py      # Tool Search（deferred 工具发现）
- worktree.py         # Git Worktree 工具

导出：BASE_TOOLS（常规定义合集）、HUB_TOOLS / AGENT_TOOLS（按需动态加载）、
get_tool_definition() / get_tool_input_schema()。
"""

from typing import Any

# 基础模块
from .agent import AGENT_TOOLS
from .agent_hub import AGENT_HUB_TOOLS
from .agent_package import AGENT_PACKAGE_TOOLS
from .base import (
    Prerequisite,
    RelatedTool,
    ToolBuilder,
    ToolDefinition,
    ToolExample,
    build_description,
    build_detail,
    filter_tools_by_category,
    infer_category,
    merge_tool_lists,
    validate_description,
    validate_tool_definition,
    validate_tool_name,
)
from .batch_web_fetch import BATCH_WEB_FETCH_TOOLS
from .browser import BROWSER_TOOLS
from .cli_anything import CLI_ANYTHING_TOOLS
from .code_quality import CODE_QUALITY_TOOLS

# 工具定义
from .config import CONFIG_TOOLS
from .filesystem import FILESYSTEM_TOOLS
from .im_channel import IM_CHANNEL_TOOLS
from .knowledge import KNOWLEDGE_BASE_TOOLS
from .lsp import LSP_TOOLS
from .mcp import MCP_TOOLS
from .memory import MEMORY_TOOLS
from .mode import MODE_TOOLS
from .notebook import NOTEBOOK_TOOLS
from .opencli import OPENCLI_TOOLS
from .org_setup import ORG_SETUP_TOOLS
from .persona import PERSONA_TOOLS
from .plan import PLAN_TOOLS
from .plugins import PLUGIN_TOOLS
from .powershell import POWERSHELL_TOOLS
from .profile import PROFILE_TOOLS
from .scheduled import SCHEDULED_TOOLS
from .search import SEARCH_TOOLS
from .skill_store import SKILL_STORE_TOOLS
from .skills import SKILLS_TOOLS
from .sleep import SLEEP_TOOLS
from .sticker import STICKER_TOOLS
from .structured_output import STRUCTURED_OUTPUT_TOOLS
from .system import SYSTEM_TOOLS
from .tool_search import TOOL_SEARCH_TOOLS
from .web_fetch import WEB_FETCH_TOOLS
from .web_search import WEB_SEARCH_TOOLS
from .worktree import WORKTREE_TOOLS

# 合并所有工具定义（不含平台连接类工具，后者由 agent 根据 hub_enabled 动态加载）
# 显式注解元素类型：各 *_TOOLS 字面量值类型异构，无注解时拼接推断退化为
# list[object]，导致下游 t.get("name") 等 dict 访问全部报 attr-defined。
BASE_TOOLS: list[dict[str, Any]] = (
    FILESYSTEM_TOOLS
    + SKILLS_TOOLS
    + MEMORY_TOOLS
    + KNOWLEDGE_BASE_TOOLS
    + BROWSER_TOOLS
    + SCHEDULED_TOOLS
    + IM_CHANNEL_TOOLS
    + SYSTEM_TOOLS
    + PROFILE_TOOLS
    + MCP_TOOLS
    + PLAN_TOOLS
    + WEB_SEARCH_TOOLS
    + WEB_FETCH_TOOLS
    + BATCH_WEB_FETCH_TOOLS
    + CODE_QUALITY_TOOLS
    + SEARCH_TOOLS
    + MODE_TOOLS
    + NOTEBOOK_TOOLS
    + PERSONA_TOOLS
    + STICKER_TOOLS
    + CONFIG_TOOLS
    + AGENT_PACKAGE_TOOLS
    + PLUGIN_TOOLS
    + POWERSHELL_TOOLS
    + TOOL_SEARCH_TOOLS
    + LSP_TOOLS
    + SLEEP_TOOLS
    + STRUCTURED_OUTPUT_TOOLS
    + WORKTREE_TOOLS
)

# 平台连接工具（Agent Hub + Skill Store），仅在 hub_enabled=True 时注册
HUB_TOOLS = AGENT_HUB_TOOLS + SKILL_STORE_TOOLS

_ALL_TOOLS = list(BASE_TOOLS) + list(HUB_TOOLS) + list(AGENT_TOOLS)
_TOOL_DEFINITIONS_BY_NAME = {tool["name"]: tool for tool in _ALL_TOOLS}


def get_tool_definition(tool_name: str) -> dict | None:
    """Return the static tool definition for a tool name, if known."""
    return _TOOL_DEFINITIONS_BY_NAME.get(tool_name)


def get_tool_input_schema(tool_name: str) -> dict:
    """Return a tool's input schema or an empty dict when unavailable."""
    tool = get_tool_definition(tool_name)
    schema = tool.get("input_schema") if tool else None
    return schema if isinstance(schema, dict) else {}


__all__ = [
    # 基础类型和工具
    "ToolDefinition",
    "ToolExample",
    "RelatedTool",
    "Prerequisite",
    "ToolBuilder",
    "validate_tool_definition",
    "validate_tool_name",
    "validate_description",
    "build_description",
    "build_detail",
    "infer_category",
    "merge_tool_lists",
    "filter_tools_by_category",
    # 工具列表
    "BASE_TOOLS",
    "HUB_TOOLS",
    "AGENT_TOOLS",
    "ORG_SETUP_TOOLS",
    "AGENT_HUB_TOOLS",
    "AGENT_PACKAGE_TOOLS",
    "SKILL_STORE_TOOLS",
    "BROWSER_TOOLS",
    "CODE_QUALITY_TOOLS",
    "FILESYSTEM_TOOLS",
    "MODE_TOOLS",
    "NOTEBOOK_TOOLS",
    "SKILLS_TOOLS",
    "MEMORY_TOOLS",
    "SCHEDULED_TOOLS",
    "SEARCH_TOOLS",
    "IM_CHANNEL_TOOLS",
    "KNOWLEDGE_BASE_TOOLS",
    "PROFILE_TOOLS",
    "SYSTEM_TOOLS",
    "MCP_TOOLS",
    "PLAN_TOOLS",
    "WEB_FETCH_TOOLS",
    "BATCH_WEB_FETCH_TOOLS",
    "WEB_SEARCH_TOOLS",
    "PERSONA_TOOLS",
    "STICKER_TOOLS",
    "CONFIG_TOOLS",
    "OPENCLI_TOOLS",
    "CLI_ANYTHING_TOOLS",
    "PLUGIN_TOOLS",
    "POWERSHELL_TOOLS",
    "TOOL_SEARCH_TOOLS",
    "LSP_TOOLS",
    "SLEEP_TOOLS",
    "STRUCTURED_OUTPUT_TOOLS",
    "WORKTREE_TOOLS",
    "get_tool_definition",
    "get_tool_input_schema",
]
