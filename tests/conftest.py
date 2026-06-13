"""共享测试 fixtures

所有需要文件系统的测试都使用 tmp_path 隔离，不污染真实的
projects/ 与 queues/ 目录，也保证单元测试不依赖外部状态。
"""

import sys
from pathlib import Path

import pytest

# 保证可以 import shared / workers 包
sys.path.insert(0, str(Path(__file__).parent.parent))

from shared.schemas import ProjectTask, ProjectConfig, Stage
from shared.storage import ProjectStore, QueueStore, KnowledgeBase


@pytest.fixture
def sample_config() -> ProjectConfig:
    """一个典型的项目配置"""
    return ProjectConfig(
        product_name="测试产品",
        product_description="一个用于测试的产品构想",
        target_platform="windows",
        tech_preference="python",
    )


@pytest.fixture
def sample_task(sample_config) -> ProjectTask:
    """一个处于 research 阶段的样例任务"""
    return ProjectTask(
        project_id="demo-project-001",
        stage=Stage.RESEARCH.value,
        product_idea="一个用于测试的产品构想",
        config=sample_config.__dict__,
    )


@pytest.fixture
def project_store(tmp_path) -> ProjectStore:
    """指向临时目录的 ProjectStore"""
    return ProjectStore(str(tmp_path / "projects"))


@pytest.fixture
def queue_store(tmp_path) -> QueueStore:
    """指向临时目录的 QueueStore"""
    return QueueStore(str(tmp_path / "queues"))


@pytest.fixture
def knowledge_base(tmp_path) -> KnowledgeBase:
    """指向临时目录的 KnowledgeBase"""
    kb_root = tmp_path / "knowledge"
    (kb_root / "best-practices").mkdir(parents=True, exist_ok=True)
    (kb_root / "templates").mkdir(parents=True, exist_ok=True)
    return KnowledgeBase(str(kb_root))
