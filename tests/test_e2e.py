"""端到端全链路集成测试 — 模拟完整 6 阶段流水线"""

import pytest

from shared.schemas import Stage, StageResult, ProjectTask
from workers.scheduler import AgentFactoryScheduler


# 各阶段 mock 返回的成功结果（带通关 metrics 和合理 token 用量）
STAGE_RESPONSES = {
    "research": lambda pid: StageResult(
        project_id=pid, stage="research", status="success",
        summary="市场规模约 50 亿美元，5 个主要竞品已识别",
        next_stage=Stage.RESEARCH.next().value,
        metrics={"data_sources": 4, "competitors": 6, "tokens_used": 50000},
    ),
    "analysis": lambda pid: StageResult(
        project_id=pid, stage="analysis", status="success",
        summary="推荐做差异化垂直工具，市场机会评分 72",
        next_stage=Stage.ANALYSIS.next().value,
        metrics={"data_backed": True, "risk_identified": True, "tokens_used": 30000},
    ),
    "design": lambda pid: StageResult(
        project_id=pid, stage="design", status="success",
        summary="微服务架构，Python FastAPI + React，3 个核心模块",
        next_stage=Stage.DESIGN.next().value,
        metrics={"tokens_used": 80000},
    ),
    "develop": lambda pid: StageResult(
        project_id=pid, stage="develop", status="success",
        summary="核心模块已实现，README 已编写",
        next_stage=Stage.DEVELOP.next().value,
        metrics={"tokens_used": 150000},
    ),
    "test": lambda pid: StageResult(
        project_id=pid, stage="test", status="success",
        summary="单元测试 45 个全部通过，安全检查无高危漏洞",
        next_stage=Stage.TEST.next().value,
        metrics={"security_pass": True, "tests_pass": True, "tokens_used": 40000},
    ),
    "release": lambda pid: StageResult(
        project_id=pid, stage="release", status="success",
        summary="已打包，发布说明已完成",
        next_stage="",  # 末阶段
        metrics={"human_approved": True, "tokens_used": 10000},
    ),
}


@pytest.fixture
def e2e_scheduler(tmp_path):
    """含宽闸门配置的调度器（让 e2e 流畅推进）"""
    import yaml
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "pipeline.yaml").write_text(
        yaml.safe_dump({
            "stages": {
                "research": {
                    "quality_gates": [{"min_data_sources": 3}, {"min_competitors": 5}],
                    "output_artifacts": ["market_report.md"],
                },
                "analysis": {
                    "quality_gates": [{"data_backed": True}, {"risk_identified": True}],
                },
                "test": {
                    "quality_gates": [{"security_pass": True}, {"tests_pass": True}],
                },
                "release": {
                    "quality_gates": [{"human_approved": True}],
                },
                "design": {"quality_gates": []},
                "develop": {"quality_gates": []},
            },
        }, allow_unicode=True),
        encoding="utf-8",
    )
    return AgentFactoryScheduler(root_dir=str(tmp_path))


class TestFullPipelineE2E:
    """全链路 6 阶段端到端测试"""

    def test_完整6阶段流水线(self, e2e_scheduler, monkeypatch):
        """创建项目 → 依次跑通 6 阶段 → 最终完成"""
        # 1. 创建项目
        pid = e2e_scheduler.create_project("全链路测试产品", "端到端验证流水线")
        assert pid

        # 确保 research 队列产物 artifacts 目录存在（闸门 artifact 检查需要）
        state = e2e_scheduler.store.load_state(pid)
        stage_dir = e2e_scheduler.store.get_project_dir(pid) / "research"
        (stage_dir / "market_report.md").write_text("# 市场报告", encoding="utf-8")

        monkeypatch.setattr(
            e2e_scheduler, "_auto_execute",
            lambda t, p, s: STAGE_RESPONSES[t.stage](t.project_id),
        )

        # 2. 逐阶段执行（process_stage 每阶段消费+推进）
        for stage_name in Stage:
            if stage_name == Stage.RESEARCH:
                result = e2e_scheduler.process_stage()  # research 已在队列
            else:
                # process_stage 推进不自动入队，手动入队并执行
                result = e2e_scheduler.process_stage(
                    project_id=pid, stage=stage_name.value
                )

            assert result.status == "success", (
                f"阶段 {stage_name.value} 失败: {result.errors}"
            )

        # 3. 验证最终状态
        final_state = e2e_scheduler.store.load_state(pid)
        assert final_state.current_stage == "release"
        assert final_state.status == "active"  # 项目未完结（release 是末阶段但 project 仍是 active）

        # 所有阶段均 success
        for stage_name in Stage:
            stage_info = final_state.stages[stage_name.value]
            assert stage_info["status"] == "success", (
                f"阶段 {stage_name.value}: {stage_info['status']}"
            )

        # 4. 验证 Token 累计
        total_tokens = sum(
            final_state.stages[s.value].get("metrics", {}).get("tokens_used", 0)
            for s in Stage
        )
        assert total_tokens == 360000  # 50000+30000+80000+150000+40000+10000

        # 5. 验证历史记录完整
        assert len(final_state.history) == 6

    def test_流水线_闸门不通过的阶段被拦截(self, e2e_scheduler, monkeypatch):
        """闸门未过时阻止推进，后续阶段不执行"""
        pid = e2e_scheduler.create_project("闸门测试产品", "验证拦截")

        # research 返回不达标 metrics
        monkeypatch.setattr(
            e2e_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"data_sources": 1, "competitors": 2},  # 不达标
            ),
        )

        result = e2e_scheduler.process_stage()  # research
        assert result.status == "needs_review"
        assert result.next_stage == ""  # 被阻止

        state = e2e_scheduler.store.load_state(pid)
        assert state.current_stage == "research"  # 未推进

    def test_流水线_重试耗尽入死信(self, e2e_scheduler, monkeypatch):
        """多次失败耗尽 retry → 死信"""
        e2e_scheduler.create_project("失败产品", "验证死信")

        # 手动将 retry_count 提到上限，清除 backoff
        tasks = e2e_scheduler.queue.peek("research")
        task = tasks[0]
        task.retry_count = task.max_retries  # 已达上限
        task.not_before = ""
        task_files = sorted((e2e_scheduler.queue.root / "research").glob("*.json"))
        task_files[0].write_text(task.to_json(), encoding="utf-8")

        monkeypatch.setattr(
            e2e_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="failed",
                errors=["模拟执行失败"],
            ),
        )

        result = e2e_scheduler.process_stage()
        assert result.status == "failed"
        assert any("死信" in e for e in result.errors)
        assert e2e_scheduler.queue.dead_letter_count() == 1
