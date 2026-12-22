"""
自进化系统全流程测试

测试项:
1. AutoEvolver 去重 + 实例隔离
2. BenchmarkEngine 验证逻辑
3. ExperimentLoop 模糊匹配 + 改进判定
4. ResearchOrg 安全检查
5. PatternLearner 工具提取 + 去重
6. 审批队列 提交/批准/应用
7. JSON fence 剥离 (纯函数部分)
8. Live: JSON fence 剥离 + 并行请求 (需要 LMStudio, 不可用时自动跳过)

原为模块级脚本 (含已删除的 prompt_optimizer 引用与 /tmp 硬编码路径),
已改写为 pytest 用例。运行: pytest tests/functional/test_live_full.py -v
Live 部分需要 LMStudio 运行在 localhost:1234, 否则自动跳过。
"""

import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from unittest.mock import MagicMock

import pytest

LMSTUDIO = "http://localhost:1234/v1"


# ================================================================
# Live 环境探测 (模块级 fixture, 不可用时跳过 live 用例)
# ================================================================


@pytest.fixture(scope="module")
def lmstudio_model() -> str:
    try:
        req = urllib.request.Request(f"{LMSTUDIO}/models")
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
            return [m["id"] for m in data.get("data", [])][0]
    except Exception:
        pytest.skip("LMStudio 不可用 (localhost:1234), 跳过 live 测试")


def _think(model: str, prompt: str, max_tokens: int = 256, timeout: int = 600) -> str:
    data = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "stream": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(f"{LMSTUDIO}/chat/completions", data=data)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            result = json.loads(r.read().decode("utf-8"))
            return result["choices"][0]["message"]["content"]
    except Exception as e:
        return f"[ERROR] {e}"


# ================================================================
# 1. AutoEvolver 去重 + 实例隔离
# ================================================================


def test_auto_evolver_dedup_instance_isolation():
    from openakita.evolution.auto_evolve import AutoEvolver

    e1 = AutoEvolver(None)
    e2 = AutoEvolver(None)

    assert not e2._is_recently_processed("cap_a")  # 实例隔离
    e1._mark_processed("cap_a")
    assert e1._is_recently_processed("cap_a")  # 标记后命中
    assert not e2._is_recently_processed("cap_a")  # 不受 e1 影响


# ================================================================
# 2. BenchmarkEngine 验证逻辑
# ================================================================


def test_benchmark_engine_verify_outcome(tmp_path):
    from openakita.evolution.benchmark import BenchmarkEngine, BenchmarkTask

    engine = BenchmarkEngine(data_dir=tmp_path / "benchmarks")

    task = BenchmarkTask(id="test", description="", category="test", expected_outcome="输出 '4950'")
    ok, _ = engine._verify_outcome(task, "结果4950正确")
    assert ok  # 数字验证匹配

    fail, reason = engine._verify_outcome(task, "结果错误")
    assert not fail
    assert "4950" in reason  # 失败原因含数字

    fail, _ = engine._verify_outcome(task, "")
    assert not fail  # 空输出不判失败


# ================================================================
# 3. ExperimentLoop 模糊匹配 + 改进判定
# ================================================================


def test_experiment_loop_fuzzy_match():
    from openakita.evolution.experiment_loop import ExperimentLoop

    r, _ = ExperimentLoop._fuzzy_match_and_replace(
        "hello\nworld\nbye\n", "hello\nworld\nbye\n", "HI\n"
    )
    assert r == "HI\n"  # 精确匹配

    r, _ = ExperimentLoop._fuzzy_match_and_replace("a  b c\n", "a b c\n", "x\n")
    assert r is not None and "x" in r  # 空白差异模糊匹配

    r, _ = ExperimentLoop._fuzzy_match_and_replace("hello world", "xyz abc def", "x")
    assert r is None  # 完全无法匹配


def test_experiment_loop_is_improvement():
    from openakita.evolution.experiment_loop import ExperimentLoop

    old = {"success_rate": 0.8, "avg_tokens": 5000, "avg_time": 10, "efficiency_score": 75}
    new_good = {"success_rate": 0.85, "avg_tokens": 4000, "avg_time": 8, "efficiency_score": 80}
    new_bad = {"success_rate": 0.7, "avg_tokens": 3000, "avg_time": 5, "efficiency_score": 70}

    assert ExperimentLoop._is_improvement(old, new_good, 0.02)  # 成功率提升+token降低→采纳
    assert not ExperimentLoop._is_improvement(old, new_bad, 0.02)  # 成功率下降→拒绝


# ================================================================
# 4. ResearchOrg 安全检查
# ================================================================


async def test_research_org_rejects_unallowed_section(tmp_path):
    from openakita.evolution.research_org import ResearchOrg, ResearchProposal

    org = ResearchOrg(MagicMock(), data_dir=tmp_path / "research", project_root=tmp_path)

    # 非法目标 section 必须被拒绝 (ALLOWED_SECTIONS 白名单)
    prop = ResearchProposal(
        agent_role="prompt_engineer",
        description="test",
        target="evil.md",
        content=json.dumps({"section": "evil.md", "original": "xxx", "proposed": "yyyyyyyyyy"}),
    )
    ok, _ = await org._apply_prompt_change(prop)
    assert not ok

    # 合法 section 但文件不存在 → 同样拒绝
    prop2 = ResearchProposal(
        agent_role="prompt_engineer",
        description="test",
        target="identity/AGENT.md",
        content=json.dumps(
            {"section": "identity/AGENT.md", "original": "x", "proposed": "y" * 100}
        ),
    )
    ok2, _ = await org._apply_prompt_change(prop2)
    assert not ok2


# ================================================================
# 5. PatternLearner 工具提取 + 去重
# ================================================================


def test_pattern_learner_extract_tools():
    from openakita.evolution.pattern_learner import PatternLearner

    nested_data = {
        "iterations": [
            {"tool_name": "read_file"},
            {
                "tool_calls": [
                    {"name": "grep", "tool_input": {}, "tool_call_id": "1"},
                    {"name": "edit_file", "arguments": {}, "tool_call_id": "2"},
                ]
            },
        ]
    }
    tools = PatternLearner._extract_tool_names(nested_data["iterations"])
    assert "read_file" in tools
    assert "grep" in tools
    assert "edit_file" in tools


def test_pattern_learner_dedup(tmp_path):
    from openakita.evolution.pattern_learner import PatternLearner, ToolPattern

    learner = PatternLearner(MagicMock(), data_dir=tmp_path / "patterns")
    patterns = [
        ToolPattern(
            category="a",
            pattern="grep read_file edit_file check",
            confidence=0.9,
            evidence_count=10,
        ),
        ToolPattern(
            category="b",
            pattern="grep edit_file read_file check lints",
            confidence=0.7,
            evidence_count=5,
        ),
    ]
    result = learner._deduplicate_patterns(patterns)
    assert len(result) == 1  # 语义去重
    assert result[0].confidence == 0.9  # 保留高置信度


# ================================================================
# 6. 审批队列 提交/批准/应用
# ================================================================


def test_approval_queue_submit_approve_reject(tmp_path):
    from openakita.evolution.approval_queue import ApprovalQueue, ApprovalRequest
    from openakita.config import settings

    queue = ApprovalQueue(data_dir=tmp_path / "approvals")

    # approve_and_apply 将 target_file 解析到 project_root 下, 用唯一测试文件名
    test_file = settings.project_root / "approval_queue_test_file.md"
    original_text = "### original section\nhello world\ngoodbye\n"
    test_file.write_text(original_text, encoding="utf-8")

    try:
        req = ApprovalRequest(
            source="test",
            agent_role="prompt_engineer",
            risk_level="low",
            title="test approval",
            description="test",
            target_file="approval_queue_test_file.md",
            original_content="hello world\n",
            proposed_content="HELLO WORLD\n",
        )
        req_id = queue.submit(req)
        assert len(req_id) == 12
        assert queue.pending_count() == 1

        ok, msg = queue.approve_and_apply(req_id)
        assert ok, f"msg={msg[:80]}"

        new_content = test_file.read_text(encoding="utf-8")
        assert "HELLO WORLD" in new_content  # 文件已被修改

        # 拒绝路径
        req2 = ApprovalRequest(
            source="test",
            agent_role="tool_developer",
            title="test2",
            description="d2",
            target_file="approval_queue_test_file.md",
            risk_level="low",
        )
        req2_id = queue.submit(req2)
        assert queue.reject(req2_id, "no need")
    finally:
        test_file.unlink(missing_ok=True)


# ================================================================
# 7. JSON fence 剥离 (纯函数)
# ================================================================


def test_strip_json_fences():
    from openakita.evolution import strip_json_fences

    data = json.loads(strip_json_fences('```json\n{"approved": true}\n```'))
    assert data["approved"] is True

    arr = json.loads(strip_json_fences('前置说明\n[{"o": "x", "p": 7}]\n后置说明'))
    assert isinstance(arr, list) and len(arr) > 0


# ================================================================
# 8. Live: LLM 实际输出 fence 剥离 + 并行请求
# ================================================================


def test_live_json_fence(lmstudio_model):
    from openakita.evolution import strip_json_fences

    resp = _think(
        lmstudio_model,
        '输出JSON: {"approved": true, "reason": "安全", "risk_level": "low"}',
        max_tokens=100,
    )
    assert not resp.startswith("[ERROR]"), resp[:80]
    data = json.loads(strip_json_fences(resp))
    assert "approved" in data


def test_live_parallel_requests(lmstudio_model):
    import time

    prompts = [f"说一个1-100的数字，只回答数字 #{i}" for i in range(1, 4)]
    t0 = time.time()
    results = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futures = {ex.submit(_think, lmstudio_model, p, 10): i for i, p in enumerate(prompts)}
        for f in as_completed(futures):
            results.append(f.result())
    elapsed = time.time() - t0

    ok_count = sum(1 for r in results if not r.startswith("[ERROR]"))
    assert ok_count == 3, f"3并行 {ok_count}/3 成功, 耗时 {elapsed:.1f}s"
    assert elapsed < 30, f"3并行耗时 {elapsed:.1f}s >= 30s"
