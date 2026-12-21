"""OpenAkita 核心模块。

导出采用懒加载，避免 ``llm.client -> core.errors`` 触发 ``core.__init__``
再反向导入 Agent/Brain 的循环依赖。
"""

from __future__ import annotations

_LAZY_EXPORTS = {
    "Agent": (".agent", "Agent"),
    "AgentState": (".agent_state", "AgentState"),
    "TaskState": (".agent_state", "TaskState"),
    "TaskStatus": (".agent_state", "TaskStatus"),
    "Brain": (".brain", "Brain"),
    "Identity": (".identity", "Identity"),
    "UserCancelledError": (".errors", "UserCancelledError"),
}

__all__ = list(_LAZY_EXPORTS)


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module = importlib.import_module(target[0], __name__)
    value = getattr(module, target[1])
    globals()[name] = value
    return value
