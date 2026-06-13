"""scheduler.py 单元测试 — 项目创建、提示构建、仪表盘、阶段处理

为避免真实调用 claude CLI，统一 monkeypatch _auto_execute 返回 None，
并在需要时屏蔽 input()。
"""

import pytest

from shared.schemas import Stage, StageResult, ProjectTask
from workers.scheduler import AgentFactoryScheduler


@pytest.fixture
def scheduler(tmp_path) -> AgentFactoryScheduler:
    """根目录指向 tmp_path 的调度器实例"""
    return AgentFactoryScheduler(root_dir=str(tmp_path))


class TestCreateProject:
    def test_create_project_返回id并入队(self, scheduler):
        pid = scheduler.create_project("测试产品", "一个产品构想")
        assert pid.startswith("")  # 非空
        # research 队列应有 1 个任务
        assert scheduler.queue.queue_depth(Stage.RESEARCH.value) == 1

    def test_create_project_初始化状态(self, scheduler):
        pid = scheduler.create_project("测试产品", "一个产品构想")
        state = scheduler.store.load_state(pid)
        assert state is not None
        assert state.current_stage == Stage.RESEARCH.value
        assert state.status == "active"

    def test_create_project_入队任务携带构想(self, scheduler):
        pid = scheduler.create_project("测试产品", "我的构想描述")
        tasks = scheduler.queue.peek(Stage.RESEARCH.value)
        assert tasks[0].project_id == pid
        assert tasks[0].product_idea == "我的构想描述"


class TestGenerateId:
    def test_id_slug化(self, scheduler):
        pid = scheduler._generate_id("My Cool App!")
        # 非字母数字被替换为 -，且小写
        assert pid.startswith("my-cool-app-")

    def test_id_包含时间戳(self, scheduler):
        pid = scheduler._generate_id("app")
        # 形如 app-YYYYMMDD-HHMMSS
        parts = pid.split("-")
        assert parts[0] == "app"
        assert len(parts) >= 3

    def test_id_去除首尾连字符(self, scheduler):
        pid = scheduler._generate_id("!!!app!!!")
        assert not pid.startswith("-")


class TestBuildStagePrompt:
    @pytest.mark.parametrize("stage", [s.value for s in Stage])
    def test_每个阶段都有提示(self, scheduler, stage):
        task = ProjectTask(project_id="p1", stage=stage, product_idea="构想X")
        prompt = scheduler._build_stage_prompt(task)
        assert prompt
        assert "构想X" in prompt

    def test_research提示含竞品要求(self, scheduler):
        task = ProjectTask(project_id="p1", stage=Stage.RESEARCH.value, product_idea="x")
        prompt = scheduler._build_stage_prompt(task)
        assert "竞品" in prompt

    def test_analysis提示含上一阶段摘要(self, scheduler):
        task = ProjectTask(
            project_id="p1",
            stage=Stage.ANALYSIS.value,
            product_idea="x",
            previous_summary="调研摘要内容",
        )
        prompt = scheduler._build_stage_prompt(task)
        assert "调研摘要内容" in prompt

    def test_未知阶段_回退默认提示(self, scheduler):
        task = ProjectTask(project_id="p1", stage="unknown", product_idea="构想Y")
        prompt = scheduler._build_stage_prompt(task)
        assert "unknown" in prompt
        assert "构想Y" in prompt


class TestDashboard:
    def test_空工厂仪表盘(self, scheduler):
        out = scheduler.dashboard()
        assert "Agent Factory Dashboard" in out
        assert "队列状态" in out

    def test_仪表盘含已创建项目(self, scheduler):
        scheduler.create_project("我的应用", "构想")
        out = scheduler.dashboard()
        assert "我的应用" in out
        assert "活跃项目: 1" in out


class TestProcessStage:
    def test_空队列返回None(self, scheduler):
        assert scheduler.process_stage() is None

    def test_消费队列任务并更新状态(self, scheduler, monkeypatch):
        pid = scheduler.create_project("测试产品", "构想")

        # 屏蔽真实 claude CLI 调用，返回一个成功结果
        def fake_auto(task, prompt_file, stage_dir):
            return StageResult(
                project_id=task.project_id,
                stage=task.stage,
                status="success",
                summary="完成",
                next_stage=Stage(task.stage).next().value,
            )

        monkeypatch.setattr(scheduler, "_auto_execute", fake_auto)

        result = scheduler.process_stage()
        assert result is not None
        assert result.status == "success"
        # 队列已被消费
        assert scheduler.queue.queue_depth(Stage.RESEARCH.value) == 0
        # 状态推进到 analysis
        state = scheduler.store.load_state(pid)
        assert state.current_stage == Stage.ANALYSIS.value

    def test_auto_execute失败回退到交互_用户无结果(self, scheduler, monkeypatch):
        scheduler.create_project("测试产品", "构想")

        # _auto_execute 抛异常 -> 进入交互分支
        def boom(*a, **k):
            raise RuntimeError("CLI 不可用")

        monkeypatch.setattr(scheduler, "_auto_execute", boom)
        monkeypatch.setattr("builtins.input", lambda *a, **k: "")

        result = scheduler.process_stage()
        # 无 result.json -> failed
        assert result.status == "failed"
        assert "用户未提供结果文件" in result.errors

    def test_process_stage_指定项目重新入队(self, scheduler, monkeypatch):
        pid = scheduler.create_project("测试产品", "构想")
        # 先消费掉初始 research 任务
        monkeypatch.setattr(
            scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
            ),
        )
        scheduler.process_stage()  # research 完成 -> analysis

        # 指定重跑 analysis 阶段
        result = scheduler.process_stage(project_id=pid, stage=Stage.ANALYSIS.value)
        assert result.stage == Stage.ANALYSIS.value

    def test_process_stage_指定不存在项目_抛错(self, scheduler):
        with pytest.raises(ValueError):
            scheduler.process_stage(project_id="ghost", stage=Stage.ANALYSIS.value)


@pytest.fixture
def gated_scheduler(tmp_path):
    """根目录含真实质量闸门配置的调度器（research 阶段定义了 min 闸门）"""
    import yaml
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "pipeline.yaml").write_text(
        yaml.safe_dump({
            "stages": {
                "research": {
                    "quality_gates": [
                        {"min_data_sources": 3},
                        {"min_competitors": 5},
                    ],
                },
            },
        }, allow_unicode=True),
        encoding="utf-8",
    )
    return AgentFactoryScheduler(root_dir=str(tmp_path))


class TestQualityGateIntegration:
    """scheduler 与质量闸门的集成行为"""

    def test_metrics不达标_标记needs_review且不推进(self, gated_scheduler, monkeypatch):
        pid = gated_scheduler.create_project("测试产品", "构想")

        # 返回 success 但 metrics 不满足闸门
        monkeypatch.setattr(
            gated_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"data_sources": 1, "competitors": 1},
            ),
        )

        result = gated_scheduler.process_stage()
        assert result.status == "needs_review"
        assert result.next_stage == ""  # 被阻止
        assert len(result.errors) == 2  # 两条闸门失败
        # 状态未推进
        state = gated_scheduler.store.load_state(pid)
        assert state.current_stage == Stage.RESEARCH.value

    def test_metrics达标_正常推进(self, gated_scheduler, monkeypatch):
        pid = gated_scheduler.create_project("测试产品", "构想")

        monkeypatch.setattr(
            gated_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"data_sources": 4, "competitors": 6},
            ),
        )

        result = gated_scheduler.process_stage()
        assert result.status == "success"
        state = gated_scheduler.store.load_state(pid)
        assert state.current_stage == Stage.ANALYSIS.value

    def test_失败结果_不触发闸门(self, gated_scheduler, monkeypatch):
        """非 success 的结果不应被闸门改写状态"""
        gated_scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            gated_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="failed",
                errors=["执行出错"],
            ),
        )
        result = gated_scheduler.process_stage()
        assert result.status == "failed"
        assert result.errors == ["执行出错"]  # 未被追加闸门原因


class TestAutoExecute:
    def test_claude_cli_不可用返回None(self, scheduler, tmp_path, monkeypatch):
        """claude --version 抛 FileNotFoundError 时优雅返回 None"""
        import subprocess

        def fake_run(*a, **k):
            raise FileNotFoundError("claude not found")

        monkeypatch.setattr(subprocess, "run", fake_run)

        task = ProjectTask(project_id="p1", stage="research", product_idea="x")
        stage_dir = tmp_path / "stage"
        stage_dir.mkdir()
        prompt_file = stage_dir / "prompt.md"
        prompt_file.write_text("prompt", encoding="utf-8")

        assert scheduler._auto_execute(task, prompt_file, stage_dir) is None
