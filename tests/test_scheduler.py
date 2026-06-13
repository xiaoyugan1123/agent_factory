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
        """非 success 的结果不应被闸门改写状态。retry 逻辑会追加重试信息。"""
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
        assert "执行出错" in result.errors  # 原始错误保留
        # 会触发自动重试（retry_count=0 < max_retries=3）
        assert any("自动重试" in e for e in result.errors)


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


class TestRetryAndDeadLetter:
    """重试与死信队列集成测试"""

    @pytest.fixture
    def rt_scheduler(self, tmp_path):
        """含 pipeline 配置（定义 backoff）的调度器"""
        import yaml
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "pipeline.yaml").write_text(
            yaml.safe_dump({
                "stages": {
                    "research": {
                        "retry": {"max_retries": 2, "backoff": 30},
                    },
                },
            }, allow_unicode=True),
            encoding="utf-8",
        )
        return AgentFactoryScheduler(root_dir=str(tmp_path))

    def test_retry_count_递增_任务重新入队(self, rt_scheduler, monkeypatch):
        """失败 & retry_count < max_retries → 重入队，not_before 设为未来"""
        rt_scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            rt_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="failed",
                errors=["网络超时"],
            ),
        )
        result = rt_scheduler.process_stage()
        assert result.status == "failed"
        # 重试信息 (task.max_retries 默认 3，与 pipeline 的 retry.max_retries 独立)
        assert any("自动重试 1/3" in e for e in result.errors)
        # 队列有重试任务
        assert rt_scheduler.queue.queue_depth("research") == 1
        # 任务有 retry_count 和 not_before
        tasks = rt_scheduler.queue.peek("research")
        assert tasks[0].retry_count == 1
        assert tasks[0].not_before  # backoff=30s 后的时间

    def test_retry超限_移入死信(self, rt_scheduler, monkeypatch):
        """retry_count 已达 max_retries → 死信队列"""
        pid = rt_scheduler.create_project("测试产品", "构想")
        # 手动把 retry_count 提高到上限 (ProjectTask.max_retries 默认=3)
        tasks = rt_scheduler.queue.peek("research")
        task = tasks[0]
        task.retry_count = 3  # = max_retries 默认值
        task_file = list((rt_scheduler.queue.root / "research").glob("*.json"))[0]
        task_file.write_text(task.to_json(), encoding="utf-8")

        monkeypatch.setattr(
            rt_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="failed",
                errors=["持续失败"],
            ),
        )
        result = rt_scheduler.process_stage()
        assert result.status == "failed"
        assert any("死信" in e for e in result.errors)
        assert rt_scheduler.queue.dead_letter_count() == 1

    def test_needs_review_不触发重试(self, gated_scheduler, monkeypatch):
        """闸门未过→needs_review，不应被 retry 逻辑改写"""
        gated_scheduler.create_project("测试产品", "构想")
        # 返回 success 但 metrics 不达标 → 闸门会置 needs_review
        monkeypatch.setattr(
            gated_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"data_sources": 0, "competitors": 0},
            ),
        )
        result = gated_scheduler.process_stage()
        assert result.status == "needs_review"
        # 不应该有重试消息
        assert not any("重试" in e for e in result.errors)
        assert not any("死信" in e for e in result.errors)

    def test_backoff_for_从pipeline读取(self, rt_scheduler):
        assert rt_scheduler._backoff_for("research") == 30

    def test_backoff_for_未知阶段默认60(self, rt_scheduler):
        assert rt_scheduler._backoff_for("unknown_stage") == 60


class TestResumeProject:
    """needs_review 复核重入集成测试"""

    def _make_needs_review(self, scheduler, monkeypatch):
        """在当前 scheduler 上创建一个处于 needs_review 状态的项目，返回 pid"""
        scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"data_sources": 0, "competitors": 0},
            ),
        )
        scheduler.process_stage()
        return scheduler.store.list_projects()[0]["id"]

    def test_approve_放行推进(self, gated_scheduler, monkeypatch):
        pid = self._make_needs_review(gated_scheduler, monkeypatch)
        state_before = gated_scheduler.store.load_state(pid)
        assert state_before.stages["research"]["status"] == "needs_review"
        assert state_before.current_stage == "research"

        gated_scheduler.resume_project(pid, action="approve")
        state_after = gated_scheduler.store.load_state(pid)
        assert state_after.stages["research"]["status"] == "success"
        assert state_after.current_stage == "analysis"

    def test_rerun_重新入队(self, gated_scheduler, monkeypatch):
        pid = self._make_needs_review(gated_scheduler, monkeypatch)

        gated_scheduler.resume_project(pid, action="rerun")
        # 任务重新入队
        assert gated_scheduler.queue.queue_depth("research") == 1
        tasks = gated_scheduler.queue.peek("research")
        assert tasks[0].retry_count == 0  # 重置
        # 状态变为 pending
        state = gated_scheduler.store.load_state(pid)
        assert state.stages["research"]["status"] == "pending"

    def test_resume_非needs_review抛错(self, scheduler):
        """active 状态不可 resume"""
        scheduler.create_project("测试产品", "构想")
        pid = scheduler.store.list_projects()[0]["id"]
        with pytest.raises(ValueError, match="只有 needs_review"):
            scheduler.resume_project(pid, action="approve")

    def test_resume_不存在项目抛错(self, scheduler):
        with pytest.raises(ValueError, match="项目不存在"):
            scheduler.resume_project("ghost", action="approve")

    def test_resume_未知操作抛错(self, gated_scheduler, monkeypatch):
        pid = self._make_needs_review(gated_scheduler, monkeypatch)
        with pytest.raises(ValueError, match="未知操作"):
            gated_scheduler.resume_project(pid, action="invalid")

    def test_approve_末阶段__完成状态(self, gated_scheduler, monkeypatch):
        """approve release 阶段（无后继）→ next_stage 为空，状态 success"""
        pid = self._make_needs_review(gated_scheduler, monkeypatch)
        # 手动将项目推到最后阶段
        state = gated_scheduler.store.load_state(pid)
        state.current_stage = "release"
        state.stages["release"] = {
            "status": "needs_review",
            "summary": "等待审批",
            "artifacts": [],
        }
        state.stages["research"]["status"] = "success"
        gated_scheduler.store.save_state(pid, state)

        gated_scheduler.resume_project(pid, action="approve")
        state_after = gated_scheduler.store.load_state(pid)
        assert state_after.stages["release"]["status"] == "success"
        assert state_after.current_stage == "release"  # 已是最后一阶段


class TestTokenBudget:
    """Token 预算强制检查测试"""

    @pytest.fixture
    def budget_scheduler(self, tmp_path):
        """含闸门配置的调度器（research 阶段闸门条件宽松）"""
        import yaml
        config_dir = tmp_path / "config"
        config_dir.mkdir()
        (config_dir / "pipeline.yaml").write_text(
            yaml.safe_dump({
                "stages": {
                    "research": {"quality_gates": []},
                    "analysis": {"quality_gates": []},
                },
            }, allow_unicode=True),
            encoding="utf-8",
        )
        return AgentFactoryScheduler(root_dir=str(tmp_path))

    def test_累计未超预算_正常推进(self, budget_scheduler, monkeypatch):
        budget_scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"tokens_used": 10000},  # 远低于 500000
            ),
        )
        result = budget_scheduler.process_stage()
        assert result.status == "success"
        assert result.next_stage == "analysis"

    def test_累计超预算_阻止推进(self, budget_scheduler, monkeypatch):
        pid = budget_scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"tokens_used": 600000},  # 超过默认 500000
            ),
        )
        result = budget_scheduler.process_stage()
        assert result.status == "needs_review"
        assert result.next_stage == ""
        assert any("预算超标" in e for e in result.errors)

    def test_末阶段不检查预算(self, budget_scheduler, monkeypatch):
        """release 没有 next_stage，不触发预算检查"""
        pid = budget_scheduler.create_project("测试产品", "构想")
        # 先消费 research 入队任务（不执行完，直接创建 release 并手动入队）
        budget_scheduler.queue.dequeue("research")  # 丢弃 research 任务

        # 手动推进到 release
        state = budget_scheduler.store.load_state(pid)
        state.current_stage = "release"
        state.stages["release"] = {"status": "pending", "artifacts": [], "summary": ""}
        state.stages["research"]["status"] = "success"
        budget_scheduler.store.save_state(pid, state)

        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage="",  # 末阶段无后继
                metrics={"tokens_used": 999999},
            ),
        )
        # 使用 process_stage(pid, "release") 直接入队+执行
        result = budget_scheduler.process_stage(project_id=pid, stage="release")
        assert result.status == "success"  # 不检查预算

    def test_跨阶段累计超预算(self, budget_scheduler, monkeypatch):
        """前一阶段已有用量，当前再加 → 累计超标"""
        pid = budget_scheduler.create_project("测试产品", "构想")

        # 先完成 research（写入 400000 tokens 到 state），推进到 analysis
        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"tokens_used": 400000},
            ),
        )
        budget_scheduler.process_stage()  # research → success

        # 手动入队 analysis + 立即执行（会用到上面的 monkeypatch → 400000 tokens）
        # 累计 400000+400000=800000 > 500000 → needs_review
        result = budget_scheduler.process_stage(project_id=pid, stage="analysis")
        assert result.status == "needs_review"
        assert any("800000" in e for e in result.errors)

    def test_自定义budget生效(self, budget_scheduler, monkeypatch):
        """task.config.budget_tokens 覆盖默认值"""
        pid = budget_scheduler.create_project("测试产品", "构想")
        # 修改入队任务的 config
        tasks = budget_scheduler.queue.peek("research")
        task = tasks[0]
        task.config["budget_tokens"] = 10000  # 降低预算
        task_files = list((budget_scheduler.queue.root / "research").glob("*.json"))
        task_files[0].write_text(task.to_json(), encoding="utf-8")

        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={"tokens_used": 15000},  # 超过 10000 自定义预算
            ),
        )
        result = budget_scheduler.process_stage()
        assert result.status == "needs_review"
        assert any("15000" in e for e in result.errors)
        assert any("10000" in e for e in result.errors)

    def test_metrics无tokens字段_不计入累计(self, budget_scheduler, monkeypatch):
        budget_scheduler.create_project("测试产品", "构想")
        monkeypatch.setattr(
            budget_scheduler, "_auto_execute",
            lambda t, p, s: StageResult(
                project_id=t.project_id, stage=t.stage, status="success",
                next_stage=Stage(t.stage).next().value,
                metrics={},  # 无 tokens_used
            ),
        )
        result = budget_scheduler.process_stage()
        assert result.status == "success"
