"""补充搜索后端测试: 已下线旧后端的兼容映射与协议验证。"""

from unittest.mock import MagicMock

import pytest

from openakita.memory.search_backends import (
    FTS5Backend,
    SearchBackend,
    create_search_backend,
)
from openakita.memory.storage import MemoryStorage


@pytest.fixture
def tmp_storage(tmp_path):
    return MemoryStorage(tmp_path / "test.db")


class TestFactoryFallbacks:
    def test_chromadb_maps_to_lancedb(self, tmp_storage):
        backend = create_search_backend("chromadb", storage=tmp_storage, vector_store=MagicMock())
        assert backend.backend_type in ("lancedb", "fts5")

    def test_chromadb_no_store_maps(self, tmp_storage):
        backend = create_search_backend("chromadb", storage=tmp_storage, vector_store=None)
        assert backend.backend_type in ("lancedb", "fts5")

    def test_api_embedding_maps_to_lancedb(self, tmp_storage):
        backend = create_search_backend("api_embedding", storage=tmp_storage, api_key="")
        assert backend.backend_type in ("lancedb", "fts5")

    def test_fts5_is_search_backend(self, tmp_storage):
        backend = FTS5Backend(tmp_storage)
        assert isinstance(backend, SearchBackend)
