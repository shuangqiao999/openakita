"""
tests/functional/ 共享 fixture。

live 类测试依赖 LMStudio (localhost:1234); 通过 llm_ok fixture 探测可用性,
测试函数自行根据返回值决定 skip (与这些脚本式测试文件的既有约定一致)。
"""

import json
import urllib.request

import pytest

LMSTUDIO_URL = "http://localhost:1234/v1"


@pytest.fixture(scope="session")
def llm_ok() -> bool:
    """LMStudio 是否可用 (返回 bool, 不直接 skip)。"""
    try:
        req = urllib.request.Request(f"{LMSTUDIO_URL}/models")
        with urllib.request.urlopen(req, timeout=5) as r:
            json.loads(r.read().decode("utf-8"))
        return True
    except Exception:
        return False
