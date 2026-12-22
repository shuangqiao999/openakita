"""
.env 动态调优 + 增量采集 + 校准验证 功能测试

原为模块级脚本（收集即执行、含 /tmp 硬编码路径与过期白名单断言），
已改写为 pytest 用例。运行: pytest tests/functional/test_env_tuner.py -v
"""

import time
from pathlib import Path

import pytest


# ================================================================
# 1. EnvTuner 读写/备份/回滚
# ================================================================


def test_env_tuner_read_apply_rollback(tmp_path):
    from openakita.evolution.env_tuner import EnvTuner

    test_env = tmp_path / "test_openakita.env"
    test_backup_dir = tmp_path / "env_test_backups"
    test_env.write_text("TUNER_TEST_PARAM=1\nEXPERIMENTS_PER_CYCLE=2\n", encoding="utf-8")

    tuner = EnvTuner(test_env, test_backup_dir)

    val = tuner.read("TUNER_TEST_PARAM")
    assert val == "1", f"Expected 1, got {val}"

    backup, ok = tuner.apply("TUNER_TEST_PARAM", "3")
    assert ok and tuner.read("TUNER_TEST_PARAM") == "3"
    assert backup is not None and backup.exists()

    tuner.rollback(backup)
    assert tuner.read("TUNER_TEST_PARAM") == "1"

    backup2, ok2 = tuner.apply("NEW_PARAM", "42")
    assert ok2 and tuner.read("NEW_PARAM") == "42"

    tuner.rollback(backup2)
    assert tuner.read("NEW_PARAM") is None


# ================================================================
# 2. EVOLVABLE_ENV_PARAMS 白名单
# ================================================================


def test_evolvable_env_params_whitelist():
    from openakita.config import EVOLVABLE_ENV_PARAMS

    assert "BENCHMARK_TASK_TIMEOUT" in EVOLVABLE_ENV_PARAMS
    assert "EXPERIMENTS_PER_CYCLE" in EVOLVABLE_ENV_PARAMS
    assert "RESEARCH_LLM_TIMEOUT" in EVOLVABLE_ENV_PARAMS

    default, mn, mx, restart = EVOLVABLE_ENV_PARAMS["BENCHMARK_TASK_TIMEOUT"]
    assert mn <= default <= mx
    assert not restart
    assert len(EVOLVABLE_ENV_PARAMS) >= 10


# ================================================================
# 3. experiment_loop env: 目标支持
# ================================================================


def test_experiment_loop_has_env_experiment():
    from openakita.evolution.experiment_loop import ExperimentLoop

    assert hasattr(ExperimentLoop, "_run_env_experiment")


# ================================================================
# 4. RuntimeMetrics 增量采集
# ================================================================


def test_runtime_metrics_incremental():
    from openakita.evolution.runtime_metrics import RuntimeMetricsCollector

    c = RuntimeMetricsCollector()
    c._save_last_ts(time.time())
    ts2 = c._load_last_ts()
    assert ts2 > 0

    snap = c.collect()
    assert snap.memory_total >= 0


# ================================================================
# 5. 全模块导入
# ================================================================


def test_evolution_module_imports():
    from openakita.evolution import (  # noqa: F401
        ConversationQualityEvaluator,
        DynamicBenchmarkGenerator,
        EnvTuner,
        QualityScore,
        RuntimeMetricsCollector,
        RuntimeSnapshot,
    )


# ================================================================
# 6. Config 新字段
# ================================================================


def test_evolution_config_fields():
    from openakita.config import settings

    assert settings.env_tuning_enabled is True
    assert settings.runtime_metrics_incremental is True
    assert settings.auto_approve_dynamic_tasks is False
    assert settings.quality_eval_validate_enabled is True


# ================================================================
# 7. ExperimentLoop._is_improvement 质量权重
# ================================================================


def test_is_improvement_quality_weight():
    from openakita.evolution.experiment_loop import ExperimentLoop

    old = {"success_rate": 0.8, "avg_tokens": 5000, "avg_time": 10, "efficiency_score": 75}
    new = {"success_rate": 0.85, "avg_tokens": 4000, "avg_time": 8, "efficiency_score": 80}

    assert ExperimentLoop._is_improvement(old, new, 0.02)  # 默认(无质量权重)
    assert ExperimentLoop._is_improvement(
        old, new, 0.02, quality_delta=0.1, quality_weight=0.3
    )  # 质量评分改善
