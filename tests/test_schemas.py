"""schemas.py 单元测试 — 阶段枚举流转与数据协议序列化"""

from datetime import datetime

import pytest

from shared.schemas import (
    Stage,
    TaskStatus,
    ProjectConfig,
    ProjectTask,
    StageResult,
    ProjectState,
)


class TestStage:
    """阶段枚举流转"""

    def test_stage_order_完整六阶段(self):
        assert [s.value for s in Stage] == [
            "research", "analysis", "design", "develop", "test", "release",
        ]

    def test_next_中间阶段_返回后继(self):
        assert Stage.RESEARCH.next() == Stage.ANALYSIS
        assert Stage.DEVELOP.next() == Stage.TEST

    def test_next_末阶段_返回None(self):
        assert Stage.RELEASE.next() is None

    def test_prev_中间阶段_返回前驱(self):
        assert Stage.ANALYSIS.prev() == Stage.RESEARCH
        assert Stage.TEST.prev() == Stage.DEVELOP

    def test_prev_首阶段_返回None(self):
        assert Stage.RESEARCH.prev() is None

    def test_stage_是字符串枚举_可直接比较(self):
        assert Stage.RESEARCH == "research"
        assert Stage("design") == Stage.DESIGN


class TestTaskStatus:
    def test_状态值齐全(self):
        values = {s.value for s in TaskStatus}
        assert values == {
            "pending", "in_progress", "success",
            "failed", "needs_review", "retrying",
        }


class TestProjectConfig:
    def test_默认值正确(self):
        cfg = ProjectConfig(product_name="X", product_description="desc")
        assert cfg.target_platform == "windows"
        assert cfg.tech_preference == "any"
        assert cfg.budget_tokens == 500000
        assert cfg.constraints == []

    def test_constraints_默认值独立(self):
        """default_factory 保证可变默认值不共享"""
        a = ProjectConfig(product_name="A", product_description="d")
        b = ProjectConfig(product_name="B", product_description="d")
        a.constraints.append("x")
        assert b.constraints == []


class TestProjectTask:
    def test_json_往返一致(self, sample_task):
        restored = ProjectTask.from_json(sample_task.to_json())
        assert restored == sample_task

    def test_from_json_接受dict(self):
        data = {"project_id": "p1", "stage": "research"}
        task = ProjectTask.from_json(data)
        assert task.project_id == "p1"
        assert task.max_retries == 3  # 默认值填充

    def test_to_json_中文不转义(self):
        task = ProjectTask(project_id="p1", stage="research", product_idea="中文构想")
        assert "中文构想" in task.to_json()

    def test_默认值(self):
        task = ProjectTask(project_id="p1", stage="research")
        assert task.retry_count == 0
        assert task.previous_artifacts == []
        assert task.config == {}


class TestStageResult:
    def test_post_init_自动填充完成时间(self):
        result = StageResult(project_id="p1", stage="research", status="success")
        assert result.completed_at  # 非空
        # 可被解析为 ISO 时间
        datetime.fromisoformat(result.completed_at)

    def test_显式completed_at不被覆盖(self):
        ts = "2026-01-01T00:00:00+00:00"
        result = StageResult(
            project_id="p1", stage="research", status="success", completed_at=ts,
        )
        assert result.completed_at == ts

    def test_json_往返一致(self):
        result = StageResult(
            project_id="p1",
            stage="research",
            status="success",
            summary="摘要",
            artifacts=["a.md"],
            next_stage="analysis",
            recommendations=["建议1"],
            metrics={"tokens": 1000},
        )
        restored = StageResult.from_json(result.to_json())
        assert restored == result

    def test_from_json_接受dict(self):
        result = StageResult.from_json(
            {"project_id": "p1", "stage": "test", "status": "failed"}
        )
        assert result.status == "failed"
        assert result.errors == []


class TestProjectState:
    def test_post_init_填充创建与更新时间(self):
        state = ProjectState(
            project_id="p1",
            product_name="X",
            product_description="d",
            current_stage="research",
            status="active",
        )
        assert state.created_at
        assert state.updated_at

    def test_json_往返一致(self):
        state = ProjectState(
            project_id="p1",
            product_name="X",
            product_description="d",
            current_stage="research",
            status="active",
            stages={"research": {"status": "pending"}},
            history=[{"stage": "research", "status": "success"}],
        )
        restored = ProjectState.from_json(state.to_json())
        assert restored == state
