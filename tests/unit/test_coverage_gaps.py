"""Coverage for previously untested modules: commands/chunker/backup/search/hub."""

from __future__ import annotations

import asyncio

import pytest

from openakita.commands.registry import CommandScope, find_command, get_commands
from openakita.knowledge.chunker import TextChunker
from openakita.search.engines import all_failed_response, filter_search_results
from openakita.utils.path_helper import is_within
from openakita.workspace.backup import create_backup, list_backups, restore_backup


def test_command_registry_lookup_and_scope():
    assert find_command("/help") is not None
    assert find_command("exit").name == "exit"
    assert find_command("quit").name == "exit"
    cli_names = {c.name for c in get_commands(CommandScope.CLI)}
    assert "status" in cli_names
    desktop_names = {c.name for c in get_commands(CommandScope.DESKTOP)}
    assert "org" in desktop_names
    assert "status" not in desktop_names


def test_chunker_splits_long_text():
    chunker = TextChunker(strategy="fixed", chunk_size=50, overlap=5, max_chunk_size=50)
    chunks = chunker.chunk("a" * 120)
    assert len(chunks) >= 2
    assert all(c.content for c in chunks)
    md = TextChunker(strategy="markdown", chunk_size=80, overlap=0, max_chunk_size=80)
    md_chunks = md.chunk("# 标题\n\n内容一\n\n## 二级\n\n内容二", file_type=".md")
    assert md_chunks


def test_workspace_backup_roundtrip(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".env").write_text("HELLO=world\n", encoding="utf-8")
    out = tmp_path / "backups"
    zip_path = create_backup(ws, str(out))
    assert zip_path.exists()
    assert list_backups(str(out))

    ws2 = tmp_path / "restored"
    ws2.mkdir()
    result = restore_backup(str(zip_path), ws2)
    assert result.get("restored_count", 0) >= 1
    assert (ws2 / ".env").read_text(encoding="utf-8") == "HELLO=world\n"


def test_search_filters_and_all_failed_response():
    results = [
        {"title": "normal news", "body": "hello"},
        {"title": "porn video", "body": "xxx"},
    ]
    filtered, removed = filter_search_results(results)
    assert removed == 1
    assert len(filtered) == 1
    payload = all_failed_response("news")
    assert "search" not in payload or "success" in payload
    assert '"success": false' in payload


def test_hub_skill_install_rejects_traversal(tmp_path):
    from openakita.hub.skill_store_client import SkillStoreClient

    client = SkillStoreClient(base_url="http://127.0.0.1:1")
    with pytest.raises(ValueError):
        asyncio.run(client.install_skill("owner/repo@../evil", target_dir=tmp_path))


def test_cli_slash_completer_and_renderer():
    from types import SimpleNamespace

    from rich.console import Console

    from openakita.cli.input import SlashCommandCompleter
    from openakita.cli.stream_renderer import render_stream

    completer = SlashCommandCompleter([("/help", "帮助"), ("/status", "状态")])
    doc = SimpleNamespace(text_before_cursor="/he")
    completions = list(completer.get_completions(doc, None))
    assert [c.text for c in completions] == ["/help"]

    async def events():
        yield {"type": "text_delta", "content": "hello "}
        yield {"type": "text_delta", "content": "world"}
        yield {"type": "done"}

    console = Console(file=__import__("io").StringIO(), force_terminal=False)
    content = asyncio.run(render_stream(events(), console))
    assert content == "hello world"


def test_is_within_uses_path_boundaries(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    inside = root / "a.txt"
    inside.write_text("x", encoding="utf-8")
    sibling = tmp_path / "root_evil" / "a.txt"
    sibling.parent.mkdir()
    sibling.write_text("x", encoding="utf-8")
    assert is_within(inside, root) is True
    assert is_within(sibling, root) is False
