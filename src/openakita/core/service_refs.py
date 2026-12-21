"""Central accessors for cross-module runtime services.

Core/orgs code should not import ``openakita.main`` private globals directly.
``main`` may register services here; a lazy fallback keeps backwards
compatibility for existing entry points.
"""

from __future__ import annotations

from typing import Any

_orchestrator: Any = None


def register_orchestrator(orchestrator: Any) -> None:
    global _orchestrator
    _orchestrator = orchestrator


def get_orchestrator() -> Any:
    if _orchestrator is not None:
        return _orchestrator
    try:
        from openakita import main as _main

        return getattr(_main, "_orchestrator", None)
    except Exception:
        return None


def get_task_queue() -> Any:
    orch = get_orchestrator()
    return getattr(orch, "_task_queue", None) if orch is not None else None


def get_profile_store() -> Any:
    orch = get_orchestrator()
    store = getattr(orch, "_profile_store", None) if orch is not None else None
    if store is not None:
        return store
    try:
        from openakita.agents.profile import get_profile_store as _get_store

        return _get_store()
    except Exception:
        return None
