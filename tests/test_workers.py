"""Worker 层单元测试 — BaseWorker 基类、6 个 Worker 子类、注册表"""

from pathlib import Path

import pytest

from shared.schemas import ProjectTask, Stage
from workers.base import BaseWorker
from workers import get_worker
from workers.research import ResearchWorker
from workers.analysis import AnalysisWorker
from workers.design import DesignWorker
from workers.develop import DevelopWorker
from workers.test import TestingWorker
from workers.release import ReleaseWorker


# ── 所有 Worker 类列表 ──────────────────────────────────────

ALL_WORKERS = [
    (ResearchWorker, "research"),
    (AnalysisWorker, "analysis"),
    (DesignWorker, "design"),
    (DevelopWorker, "develop"),
    (TestingWorker, "test"),
    (ReleaseWorker, "release"),
]


class TestBaseWorker:
    def test_stage默认空字符串(self):
        worker = BaseWorker(pipeline_config="config/pipeline.yaml")
        assert worker.stage == ""

    def test_build_prompt_默认含构想(self):
        worker = BaseWorker()
        worker.stage = "test"
        task = ProjectTask(project_id="p1", stage="test", product_idea="构想X")
        prompt = worker.build_prompt(task)
        assert "构想X" in prompt
        assert "test" in prompt

    def test_result_schema_默认None(self):
        assert BaseWorker().result_schema() is None

    def test_pipeline_缺失时_元数据为空(self):
        worker = BaseWorker(pipeline_config="/nonexistent/pipeline.yaml")
        worker.stage = "research"
        assert worker.quality_gates == []
        assert worker.output_artifacts == []
        assert worker.retry_config == {}

    def test_pipeline_真实配置_元数据可读(self):
        worker = BaseWorker()
        worker.stage = "research"
        gates = worker.quality_gates
        assert len(gates) == 2  # min_data_sources, min_competitors
        assert worker.retry_config.get("max_retries") == 3

    def test_阶段无配置_元数据为空(self):
        worker = BaseWorker()
        worker.stage = "nonexistent_stage"
        assert worker.quality_gates == []
        assert worker.output_artifacts == []


class TestAllWorkers:
    @pytest.mark.parametrize("cls,stage_name", ALL_WORKERS)
    def test_stage属性正确(self, cls, stage_name):
        worker = cls()
        assert worker.stage == stage_name

    @pytest.mark.parametrize("cls,stage_name", ALL_WORKERS)
    def test_build_prompt非空且含项目信息(self, cls, stage_name):
        worker = cls()
        task = ProjectTask(
            project_id="p1", stage=stage_name,
            product_idea="测试构想",
            previous_summary="上一阶段总结",
        )
        prompt = worker.build_prompt(task)
        assert prompt  # 非空
        assert "测试构想" in prompt

    @pytest.mark.parametrize("cls,stage_name", ALL_WORKERS)
    def test_实例有pipeline元数据(self, cls, stage_name):
        worker = cls()
        # 每个 Worker 都应该能从真实 pipeline.yaml 读取配置
        assert isinstance(worker.retry_config, dict)
        # research/analysis/design 在 pipeline 中有 output_artifacts
        assert isinstance(worker.output_artifacts, list)

    def test_research_worker有schema(self):
        worker = ResearchWorker()
        schema = worker.result_schema()
        assert schema["type"] == "object"
        assert "market_size" in schema["properties"]

    def test_analysis_worker有schema(self):
        worker = AnalysisWorker()
        schema = worker.result_schema()
        assert schema["type"] == "object"

    def test_design_worker有schema(self):
        worker = DesignWorker()
        schema = worker.result_schema()
        assert schema["type"] == "object"

    def test_develop_worker无schema(self):
        assert DevelopWorker().result_schema() is None

    def test_test_worker无schema(self):
        assert TestingWorker().result_schema() is None

    def test_release_worker无schema(self):
        assert ReleaseWorker().result_schema() is None


class TestingWorkerRegistry:
    @pytest.mark.parametrize("stage_name", [
        "research", "analysis", "design", "develop", "test", "release",
    ])
    def test_get_worker_返回正确类型(self, stage_name):
        worker = get_worker(stage_name)
        assert worker.stage == stage_name
        assert isinstance(worker, BaseWorker)

    def test_get_worker_缓存(self):
        """连续获取同类型返回不同实例（每次调用独立）"""
        w1 = get_worker("research")
        w2 = get_worker("research")
        assert w1 is not w2  # 新实例
        assert isinstance(w1, ResearchWorker)

    def test_get_worker_未知阶段抛错(self):
        with pytest.raises(ValueError):
            get_worker("unknown_phase")

    def test_research_worker_prompt含竞品关键词(self):
        worker = get_worker("research")
        task = ProjectTask(project_id="p1", stage="research", product_idea="构想")
        prompt = worker.build_prompt(task)
        assert "竞品" in prompt or "competitor" in prompt.lower()


class TestSchedulerWorkerIntegration:
    """Worker 与 scheduler 的集成冒烟测试"""

    def test_scheduler_使用worker构建prompt(self, tmp_path):
        """验证 scheduler 内部通过 Worker 生成 prompt"""
        from workers.scheduler import AgentFactoryScheduler
        s = AgentFactoryScheduler(root_dir=str(tmp_path))
        task = ProjectTask(project_id="p1", stage="research", product_idea="集成测试构想")
        prompt = s._build_stage_prompt(task)
        assert "集成测试构想" in prompt
        assert "竞品" in prompt  # ResearchWorker 的 prompt 含此关键词

    def test_scheduler_未知阶段回退fallback(self, tmp_path):
        """Worker 不可用时走硬编码回退"""
        from workers.scheduler import AgentFactoryScheduler
        s = AgentFactoryScheduler(root_dir=str(tmp_path))
        task = ProjectTask(project_id="p1", stage="unknown_stage", product_idea="x")
        prompt = s._build_stage_prompt(task)
        assert "x" in prompt  # fallback 仍然包含产品构想
