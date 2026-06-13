"""storage.py 单元测试 — 项目存储、文件队列、知识库

全部使用 tmp_path fixture 隔离文件系统。
"""

from datetime import datetime, timezone, timedelta

import pytest

from shared.schemas import ProjectTask, StageResult, ProjectState, Stage


class TestProjectStore:
    def test_init_project_创建目录与状态(self, project_store, sample_task):
        state = project_store.init_project(sample_task)

        assert state.project_id == sample_task.project_id
        assert state.current_stage == Stage.RESEARCH.value
        assert state.status == "active"
        # 每个阶段都有目录
        project_dir = project_store.get_project_dir(sample_task.project_id)
        for stage in Stage:
            assert (project_dir / stage.value).is_dir()
        # state.json 已落盘
        assert (project_dir / "state.json").exists()

    def test_init_project_所有阶段初始为pending(self, project_store, sample_task):
        state = project_store.init_project(sample_task)
        for stage in Stage:
            assert state.stages[stage.value]["status"] == "pending"

    def test_save_load_state_往返(self, project_store, sample_task):
        project_store.init_project(sample_task)
        loaded = project_store.load_state(sample_task.project_id)
        assert isinstance(loaded, ProjectState)
        assert loaded.project_id == sample_task.project_id

    def test_load_state_不存在返回None(self, project_store):
        assert project_store.load_state("不存在的项目") is None

    def test_update_stage_成功时推进到下一阶段(self, project_store, sample_task):
        project_store.init_project(sample_task)
        result = StageResult(
            project_id=sample_task.project_id,
            stage=Stage.RESEARCH.value,
            status="success",
            summary="调研完成",
            artifacts=["market_report.md"],
            next_stage=Stage.ANALYSIS.value,
        )
        project_store.update_stage(sample_task.project_id, result)

        state = project_store.load_state(sample_task.project_id)
        assert state.current_stage == Stage.ANALYSIS.value
        assert state.stages[Stage.RESEARCH.value]["status"] == "success"
        assert state.stages[Stage.ANALYSIS.value]["status"] == "in_progress"

    def test_update_stage_失败时不推进(self, project_store, sample_task):
        project_store.init_project(sample_task)
        result = StageResult(
            project_id=sample_task.project_id,
            stage=Stage.RESEARCH.value,
            status="failed",
            errors=["调研数据不足"],
            next_stage=Stage.ANALYSIS.value,
        )
        project_store.update_stage(sample_task.project_id, result)

        state = project_store.load_state(sample_task.project_id)
        assert state.current_stage == Stage.RESEARCH.value  # 仍停留

    def test_update_stage_记录历史(self, project_store, sample_task):
        project_store.init_project(sample_task)
        result = StageResult(
            project_id=sample_task.project_id,
            stage=Stage.RESEARCH.value,
            status="success",
            summary="x" * 300,  # 验证截断为 200
            next_stage=Stage.ANALYSIS.value,
        )
        project_store.update_stage(sample_task.project_id, result)

        state = project_store.load_state(sample_task.project_id)
        assert len(state.history) == 1
        assert state.history[0]["stage"] == Stage.RESEARCH.value
        assert len(state.history[0]["summary"]) == 200

    def test_update_stage_项目不存在_静默返回(self, project_store):
        result = StageResult(project_id="ghost", stage="research", status="success")
        # 不应抛异常
        project_store.update_stage("ghost", result)

    def test_save_load_artifact_往返(self, project_store, sample_task):
        project_store.init_project(sample_task)
        path = project_store.save_artifact(
            sample_task.project_id, "research", "report.md", "# 报告\n内容"
        )
        assert path
        content = project_store.load_artifact(
            sample_task.project_id, "research", "report.md"
        )
        assert content == "# 报告\n内容"

    def test_load_artifact_不存在返回None(self, project_store, sample_task):
        project_store.init_project(sample_task)
        assert project_store.load_artifact(
            sample_task.project_id, "research", "missing.md"
        ) is None

    def test_save_artifact_自动创建子目录(self, project_store, sample_task):
        project_store.init_project(sample_task)
        # src/ 子目录默认不存在
        path = project_store.save_artifact(
            sample_task.project_id, "develop", "src/main.py", "print(1)"
        )
        assert path

    def test_list_projects_按更新时间倒序(self, project_store):
        t1 = ProjectTask(project_id="proj-a", stage="research")
        t2 = ProjectTask(project_id="proj-b", stage="research")
        project_store.init_project(t1)
        project_store.init_project(t2)
        # 让 proj-a 更新时间更晚
        state_a = project_store.load_state("proj-a")
        project_store.save_state("proj-a", state_a)

        projects = project_store.list_projects()
        ids = [p["id"] for p in projects]
        assert set(ids) == {"proj-a", "proj-b"}
        assert ids[0] == "proj-a"  # 最近更新在前

    def test_list_projects_忽略无state目录(self, project_store, sample_task):
        project_store.init_project(sample_task)
        # 创建一个没有 state.json 的杂项目录
        (project_store.root / "junk").mkdir()
        projects = project_store.list_projects()
        assert all(p["id"] != "junk" for p in projects)


class TestQueueStore:
    def test_enqueue_dequeue_fifo(self, queue_store):
        t1 = ProjectTask(project_id="p1", stage="research")
        t2 = ProjectTask(project_id="p2", stage="research")
        queue_store.enqueue("research", t1)
        queue_store.enqueue("research", t2)

        first = queue_store.dequeue("research")
        second = queue_store.dequeue("research")
        assert first.project_id == "p1"
        assert second.project_id == "p2"

    def test_dequeue_空队列返回None(self, queue_store):
        assert queue_store.dequeue("research") is None

    def test_dequeue_消费后删除文件(self, queue_store):
        queue_store.enqueue("research", ProjectTask(project_id="p1", stage="research"))
        assert queue_store.queue_depth("research") == 1
        queue_store.dequeue("research")
        assert queue_store.queue_depth("research") == 0

    def test_peek_不消费(self, queue_store):
        queue_store.enqueue("research", ProjectTask(project_id="p1", stage="research"))
        peeked = queue_store.peek("research")
        assert len(peeked) == 1
        assert queue_store.queue_depth("research") == 1  # 仍在队列

    def test_peek_limit生效(self, queue_store):
        for i in range(5):
            queue_store.enqueue("research", ProjectTask(project_id=f"p{i}", stage="research"))
        assert len(queue_store.peek("research", limit=3)) == 3

    def test_queue_depth(self, queue_store):
        assert queue_store.queue_depth("analysis") == 0
        queue_store.enqueue("analysis", ProjectTask(project_id="p1", stage="analysis"))
        assert queue_store.queue_depth("analysis") == 1

    def test_all_depths_覆盖所有阶段(self, queue_store):
        depths = queue_store.all_depths()
        assert set(depths.keys()) == {s.value for s in Stage}
        assert all(d == 0 for d in depths.values())

    def test_enqueue_返回文件路径(self, queue_store):
        path = queue_store.enqueue("research", ProjectTask(project_id="p1", stage="research"))
        assert path.endswith(".json")


class TestKnowledgeBase:
    def test_add_get_best_practice_往返(self, knowledge_base):
        knowledge_base.add_best_practice("python-testing", "# pytest 最佳实践")
        assert knowledge_base.get_best_practice("python-testing") == "# pytest 最佳实践"

    def test_get_best_practice_不存在返回None(self, knowledge_base):
        assert knowledge_base.get_best_practice("missing") is None

    def test_search_knowledge_关键词命中(self, knowledge_base):
        knowledge_base.add_best_practice("topic1", "内容关于 pytest 测试框架")
        knowledge_base.add_best_practice("topic2", "内容关于 docker 部署")
        results = knowledge_base.search_knowledge("pytest")
        assert len(results) == 1
        assert "topic1" in results[0]

    def test_search_knowledge_无命中返回空(self, knowledge_base):
        knowledge_base.add_best_practice("topic1", "无关内容")
        assert knowledge_base.search_knowledge("不存在的关键词xyz") == []


class TestQueueStoreDeadLetter:
    def test_dead_letter_写入(self, queue_store):
        task = ProjectTask(project_id="p1", stage="research")
        queue_store.dead_letter(task, "测试失败原因")
        assert queue_store.dead_letter_count() == 1

    def test_dead_letter_记录原因和时间(self, queue_store):
        task = ProjectTask(project_id="p1", stage="research")
        queue_store.dead_letter(task, "超时")
        assert "_dead_reason" in task.quality_checks
        assert task.quality_checks["_dead_reason"] == "超时"
        assert "_dead_at" in task.quality_checks

    def test_dead_letter_count_空目录(self, queue_store):
        assert queue_store.dead_letter_count() == 0

    def test_multiple_dead_letter(self, queue_store):
        queue_store.dead_letter(ProjectTask(project_id="p1", stage="research"), "原因1")
        queue_store.dead_letter(ProjectTask(project_id="p2", stage="design"), "原因2")
        assert queue_store.dead_letter_count() == 2


class TestQueueStoreTimestampFilter:
    def test_dequeue_跳过未来not_before(self, queue_store):
        """payload 还未到达重试时间，应被跳过，取下一个"""
        now = datetime.now(timezone.utc)
        # 第一个任务 1 小时后才能重试
        t1 = ProjectTask(
            project_id="future",
            stage="research",
            not_before=(now + timedelta(hours=1)).isoformat(),
        )
        t2 = ProjectTask(project_id="ready", stage="research")
        queue_store.enqueue("research", t1)
        queue_store.enqueue("research", t2)

        result = queue_store.dequeue("research")
        assert result.project_id == "ready"  # 跳过 t1

    def test_dequeue_全部未到期返回None(self, queue_store):
        now = datetime.now(timezone.utc)
        t1 = ProjectTask(
            project_id="p1",
            stage="research",
            not_before=(now + timedelta(hours=2)).isoformat(),
        )
        queue_store.enqueue("research", t1)
        assert queue_store.dequeue("research") is None

    def test_dequeue_not_before已到期_可取(self, queue_store):
        now = datetime.now(timezone.utc)
        t1 = ProjectTask(
            project_id="expired",
            stage="research",
            not_before=(now - timedelta(seconds=5)).isoformat(),
        )
        queue_store.enqueue("research", t1)
        result = queue_store.dequeue("research")
        assert result is not None
        assert result.project_id == "expired"

    def test_dequeue_not_before为空_正常取走(self, queue_store):
        queue_store.enqueue("research", ProjectTask(project_id="normal", stage="research"))
        assert queue_store.dequeue("research") is not None

    def test_dequeue_损坏JSON_跳过(self, queue_store):
        """队列中存在损坏文件时跳过，不影响后续任务"""
        queue_dir = queue_store.root / "research"
        # 文件名需按字典序排在正常任务之前，才会先被尝试读取
        (queue_dir / "0000_bad.json").write_text("这不是json", encoding="utf-8")
        queue_store.enqueue("research", ProjectTask(project_id="good", stage="research"))
        result = queue_store.dequeue("research")
        assert result is not None
        assert result.project_id == "good"

    def test_dequeue_not_before无效时间格式_跳过过滤(self, queue_store):
        """非法 not_before 字符串不阻塞任务提取"""
        t1 = ProjectTask(project_id="bad-date", stage="research", not_before="invalid-date")
        queue_store.enqueue("research", t1)
        result = queue_store.dequeue("research")
        assert result is not None
        assert result.project_id == "bad-date"


class TestQueueStoreConcurrency:
    """并发安全验证：多线程同时 enqueue/dequeue 不丢任务不重复"""

    def test_并发enqueue不丢失(self, queue_store):
        import threading
        errors = []

        def enqueue_n(n):
            for i in range(n):
                try:
                    queue_store.enqueue(
                        "research",
                        ProjectTask(
                            project_id=f"p{threading.get_ident()}-{i}",
                            stage="research",
                        ),
                    )
                except Exception as e:
                    errors.append(str(e))

        threads = [threading.Thread(target=enqueue_n, args=(50,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not errors
        # 4 线程 × 50 = 200 条任务
        assert queue_store.queue_depth("research") == 200

    def test_并发dequeue不重复消费(self, queue_store):
        import threading

        # 先写入 100 条
        for i in range(100):
            queue_store.enqueue("research", ProjectTask(project_id=f"p{i}", stage="research"))

        consumed_ids = []
        id_lock = threading.Lock()

        def consume():
            while True:
                task = queue_store.dequeue("research")
                if task is None:
                    break
                with id_lock:
                    consumed_ids.append(task.project_id)

        threads = [threading.Thread(target=consume) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 每个任务只被消费一次，无重复无丢失
        assert sorted(consumed_ids) == sorted([f"p{i}" for i in range(100)])
