"""Agent Factory - 存储层：项目状态、知识库、队列操作"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from filelock import FileLock

from .schemas import ProjectState, ProjectTask, StageResult, Stage, TaskStatus


class ProjectStore:
    """项目持久化存储"""

    def __init__(self, root_dir: str = "projects"):
        self.root = Path(root_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def get_project_dir(self, project_id: str) -> Path:
        return self.root / project_id

    def init_project(self, task: ProjectTask) -> ProjectState:
        """初始化新项目"""
        project_dir = self.get_project_dir(task.project_id)
        project_dir.mkdir(parents=True, exist_ok=True)

        # 创建各阶段产出目录
        for stage in Stage:
            (project_dir / stage.value).mkdir(exist_ok=True)

        state = ProjectState(
            project_id=task.project_id,
            product_name=task.config.get("product_name", task.project_id),
            product_description=task.product_idea,
            current_stage=Stage.RESEARCH.value,
            status="active",
            stages={
                stage.value: {"status": "pending", "artifacts": [], "summary": ""}
                for stage in Stage
            },
        )

        self.save_state(task.project_id, state)
        return state

    def save_state(self, project_id: str, state: ProjectState):
        """保存项目状态"""
        state.updated_at = datetime.now(timezone.utc).isoformat()
        state_file = self.get_project_dir(project_id) / "state.json"
        state_file.write_text(state.to_json(), encoding="utf-8")

    def load_state(self, project_id: str) -> Optional[ProjectState]:
        """加载项目状态"""
        state_file = self.get_project_dir(project_id) / "state.json"
        if not state_file.exists():
            return None
        return ProjectState.from_json(state_file.read_text(encoding="utf-8"))

    def update_stage(self, project_id: str, result: StageResult):
        """更新阶段结果"""
        state = self.load_state(project_id)
        if not state:
            return

        state.stages[result.stage] = {
            "status": result.status,
            "summary": result.summary,
            "artifacts": result.artifacts,
            "metrics": result.metrics,
            "completed_at": result.completed_at,
            "errors": result.errors,
        }

        # 推进到下一阶段
        if result.status == "success" and result.next_stage:
            state.current_stage = result.next_stage
            state.stages[result.next_stage]["status"] = "in_progress"

        # 记录历史
        state.history.append({
            "stage": result.stage,
            "status": result.status,
            "timestamp": result.completed_at,
            "summary": result.summary[:200],
        })

        self.save_state(project_id, state)

    def save_artifact(self, project_id: str, stage: str, filename: str, content: str):
        """保存阶段产物"""
        artifact_path = self.get_project_dir(project_id) / stage / filename
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_path.write_text(content, encoding="utf-8")
        return str(artifact_path)

    def load_artifact(self, project_id: str, stage: str, filename: str) -> Optional[str]:
        """加载阶段产物"""
        artifact_path = self.get_project_dir(project_id) / stage / filename
        if not artifact_path.exists():
            return None
        return artifact_path.read_text(encoding="utf-8")

    def list_projects(self) -> list[dict]:
        """列出所有项目"""
        projects = []
        for d in self.root.iterdir():
            if d.is_dir():
                state = self.load_state(d.name)
                if state:
                    projects.append({
                        "id": state.project_id,
                        "name": state.product_name,
                        "stage": state.current_stage,
                        "status": state.status,
                        "updated": state.updated_at,
                    })
        return sorted(projects, key=lambda p: p["updated"], reverse=True)


class QueueStore:
    """文件系统消息队列"""

    def __init__(self, queue_dir: str = "queues"):
        self.root = Path(queue_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        for stage in Stage:
            (self.root / stage.value).mkdir(exist_ok=True)
        # 每个阶段一个锁文件，防止多进程并发消费
        self._lock_dir = self.root / ".locks"
        self._lock_dir.mkdir(exist_ok=True)

    def _lock_for(self, stage: str) -> FileLock:
        """获取某阶段的文件锁"""
        return FileLock(self._lock_dir / f"{stage}.lock")

    def enqueue(self, stage: str, task: ProjectTask) -> str:
        """将任务推入队列（线程/进程安全）"""
        with self._lock_for(stage):
            queue_dir = self.root / stage
            # 使用时间戳 + 项目 ID 作为文件名，保证顺序
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
            task_file = queue_dir / f"{timestamp}_{task.project_id}.json"
            task_file.write_text(task.to_json(), encoding="utf-8")
            return str(task_file)

    def dequeue(self, stage: str) -> Optional[ProjectTask]:
        """从队列取出下一个到期任务（线程/进程安全，FIFO，跳过未到时间的重试任务）"""
        with self._lock_for(stage):
            queue_dir = self.root / stage
            tasks = sorted(queue_dir.glob("*.json"))
            if not tasks:
                return None

            now = datetime.now(timezone.utc)
            for task_file in tasks:
                try:
                    task = ProjectTask.from_json(task_file.read_text(encoding="utf-8"))
                except Exception:
                    # 损坏文件跳过（后续可移入死信，当前保守处理）
                    continue

                # 重试任务还未到 backoff 时间，跳过
                if task.not_before:
                    try:
                        not_before = datetime.fromisoformat(task.not_before)
                        if not_before > now:
                            continue
                    except ValueError:
                        pass  # 时间解析失败则跳过过滤

                task_file.unlink()  # 消费后删除
                return task

            return None

    def peek(self, stage: str, limit: int = 10) -> list[ProjectTask]:
        """查看队列中的任务（不消费）"""
        queue_dir = self.root / stage
        tasks = sorted(queue_dir.glob("*.json"))[:limit]
        return [ProjectTask.from_json(t.read_text(encoding="utf-8")) for t in tasks]

    def queue_depth(self, stage: str) -> int:
        """队列深度"""
        return len(list((self.root / stage).glob("*.json")))

    def all_depths(self) -> dict:
        """所有队列的深度"""
        return {stage.value: self.queue_depth(stage.value) for stage in Stage}

    def dead_letter(self, task: ProjectTask, reason: str = ""):
        """将任务移入死信队列"""
        dl_dir = self.root / "dead-letter"
        dl_dir.mkdir(exist_ok=True)
        task.quality_checks["_dead_reason"] = reason
        task.quality_checks["_dead_at"] = datetime.now(timezone.utc).isoformat()
        dl_file = dl_dir / f"{task.project_id}.dead.json"
        dl_file.write_text(task.to_json(), encoding="utf-8")

    def dead_letter_count(self) -> int:
        """死信队列中任务数"""
        dl_dir = self.root / "dead-letter"
        if not dl_dir.exists():
            return 0
        return len(list(dl_dir.glob("*.dead.json")))


class KnowledgeBase:
    """知识库 — 向量嵌入 + 结构化检索的轻量实现"""

    def __init__(self, kb_dir: str = "knowledge"):
        self.root = Path(kb_dir)

    def add_best_practice(self, topic: str, content: str):
        """添加最佳实践"""
        file = self.root / "best-practices" / f"{topic}.md"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def get_best_practice(self, topic: str) -> Optional[str]:
        """获取最佳实践"""
        file = self.root / "best-practices" / f"{topic}.md"
        if file.exists():
            return file.read_text(encoding="utf-8")
        return None

    def search_knowledge(self, query: str) -> list[str]:
        """简单的关键词搜索（后续可替换为向量检索）"""
        results = []
        for md_file in self.root.rglob("*.md"):
            content = md_file.read_text(encoding="utf-8")
            if any(word in content.lower() for word in query.lower().split()):
                results.append(str(md_file))
        return results
