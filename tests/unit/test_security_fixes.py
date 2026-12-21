"""Regression tests for security hardening and reliability fixes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openakita.agents.task_queue import Priority, TaskQueue
from openakita.scheduler.triggers import CronTrigger
from openakita.tools.mcp_workspace import validate_server_name
from openakita.utils.subprocess_env import scrub_sensitive_env


def _request(origin: str | None = None, host: str = "127.0.0.1"):
    headers = {}
    if origin is not None:
        headers["origin"] = origin
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=host))


def test_local_origin_check_rejects_foreign_origin() -> None:
    from openakita.api.auth import _is_trusted_local_origin

    assert _is_trusted_local_origin(_request()) is True
    assert _is_trusted_local_origin(_request("http://localhost:1420")) is True
    assert _is_trusted_local_origin(_request("tauri://localhost")) is True
    assert _is_trusted_local_origin(_request("https://evil.example")) is False


def test_scrub_sensitive_env_strips_credentials() -> None:
    env = {
        "PATH": "/usr/bin",
        "OPENAI_API_KEY": "sk-secret",
        "GITHUB_TOKEN": "ghp_secret",
        "MY_PASSWORD": "pw",
        "NORMAL_VAR": "ok",
    }
    scrubbed = scrub_sensitive_env(env)
    assert scrubbed["PATH"] == "/usr/bin"
    assert scrubbed["NORMAL_VAR"] == "ok"
    assert "OPENAI_API_KEY" not in scrubbed
    assert "GITHUB_TOKEN" not in scrubbed
    assert "MY_PASSWORD" not in scrubbed


@pytest.mark.parametrize("name", ["../evil", "a/b", "a\\b", "..", "", ".hidden"])
def test_mcp_server_name_rejects_traversal(name: str) -> None:
    with pytest.raises(ValueError):
        validate_server_name(name)


def test_mcp_server_name_accepts_normal() -> None:
    assert validate_server_name("weather-mcp_v1.0") == "weather-mcp_v1.0"


def test_cron_rejects_out_of_range_and_zero_step() -> None:
    with pytest.raises(ValueError):
        CronTrigger("60 * * * *")
    with pytest.raises(ValueError):
        CronTrigger("*/0 * * * *")
    with pytest.raises(ValueError):
        CronTrigger("* * * * 8")


def test_cron_day_of_month_and_weekday_use_or_semantics() -> None:
    trigger = CronTrigger("0 0 1 * 1")
    # Both DOM and DOW restricted => either matches.
    assert trigger._matches(__import__("datetime").datetime(2026, 6, 1, 0, 0))
    assert trigger._matches(__import__("datetime").datetime(2026, 6, 8, 0, 0))


def test_cron_impossible_date_raises() -> None:
    trigger = CronTrigger("0 0 31 2 *")
    with pytest.raises(ValueError):
        trigger.get_next_run_time()


@pytest.mark.asyncio
async def test_task_queue_propagates_dependency_failure() -> None:
    async def handler(task):
        if task.payload.get("fail"):
            raise RuntimeError("boom")
        return "ok"

    q = TaskQueue(max_concurrent=2, cleanup_interval=0)
    q.set_handler(handler)
    await q.start()
    try:
        a = await q.enqueue("s", "a", {"fail": True}, Priority.NORMAL)
        b = await q.enqueue("s", "a", {"name": "B"}, Priority.NORMAL, depends_on=[a])
        with pytest.raises(RuntimeError):
            await q.wait_for(a, timeout=5)
        with pytest.raises(RuntimeError):
            await q.wait_for(b, timeout=1)
        assert q.get_stats()["blocked_by_deps"] == 0
    finally:
        await q.stop()
