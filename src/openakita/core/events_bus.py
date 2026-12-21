"""Decoupled event broadcast bridge for the core layer.

Core modules must not import the API layer at module import time (that creates
an API <-> core import cycle). The API layer registers its broadcaster here at
startup; when running headless, broadcasts are silently dropped unless a
fallback broadcaster is available.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

EventBroadcaster = Callable[[str, Any], Awaitable[None]]

_broadcaster: EventBroadcaster | None = None


def set_event_broadcaster(broadcaster: EventBroadcaster | None) -> None:
    """Register (or clear) the process-wide event broadcaster."""
    global _broadcaster
    _broadcaster = broadcaster


async def broadcast_event(event: str, data: Any = None) -> None:
    """Broadcast an event through the registered API broadcaster, if any."""
    if _broadcaster is None:
        return
    try:
        await _broadcaster(event, data)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("event broadcast failed (%s): %s", event, exc)
