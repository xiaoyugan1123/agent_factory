"""Agent Factory - 阶段间数据协议定义"""

import json
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Optional, Any
from dataclasses import dataclass, field, asdict


class Stage(str, Enum):
    RESEARCH = "research"
    ANALYSIS = "analysis"
    DESIGN = "design"
    DEVELOP = "develop"
    TEST = "test"
    RELEASE = "release"

    def next(self) -> Optional["Stage"]:
        order = list(Stage)
        idx = order.index(self)
        return order[idx + 1] if idx + 1 < len(order) else None

    def prev(self) -> Optional["Stage"]:
        order = list(Stage)
        idx = order.index(self)
        return order[idx - 1] if idx > 0 else None


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    SUCCESS = "success"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"
    RETRYING = "retrying"


@dataclass
class ProjectConfig:
    """项目全局配置"""
    product_name: str
    product_description: str
    target_platform: str = "windows"  # windows / mac / linux / cross-platform
    tech_preference: str = "any"      # python / rust / electron / any
    budget_tokens: int = 500000
    monetization: str = ""            # freemium / paid / opensource
    target_users: str = ""
    constraints: list[str] = field(default_factory=list)


@dataclass
class ProjectTask:
    """在队列间传递的项目任务"""
    project_id: str
    stage: str
    product_idea: str = ""
    previous_summary: str = ""
    previous_artifacts: list[str] = field(default_factory=list)
    config: dict = field(default_factory=dict)
    retry_count: int = 0
    max_retries: int = 3
    not_before: str = ""  # ISO timestamp，dequeue 跳过 not_before > now 的任务（重试 backoff）
    quality_checks: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, data: str | dict) -> "ProjectTask":
        if isinstance(data, str):
            data = json.loads(data)
        return cls(**data)


@dataclass
class StageResult:
    """每个阶段的产出"""
    project_id: str
    stage: str
    status: str  # success / failed / needs_review
    summary: str = ""
    artifacts: list[str] = field(default_factory=list)
    next_stage: str = ""
    recommendations: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)  # token 用量、耗时等
    completed_at: str = ""

    def __post_init__(self):
        if not self.completed_at:
            self.completed_at = datetime.now(timezone.utc).isoformat()

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, data: str | dict) -> "StageResult":
        if isinstance(data, str):
            data = json.loads(data)
        return cls(**data)


@dataclass
class ProjectState:
    """项目完整状态（持久化到 state.json）"""
    project_id: str
    product_name: str
    product_description: str
    current_stage: str
    status: str  # active / completed / failed / paused
    stages: dict[str, dict] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""
    history: list[dict] = field(default_factory=list)

    def __post_init__(self):
        now = datetime.now(timezone.utc).isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, data: str | dict) -> "ProjectState":
        if isinstance(data, str):
            data = json.loads(data)
        return cls(**data)


# 各阶段的标准输入/输出 schema（JSON Schema 用于 Workflow 的结构化输出）

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "market_size": {"type": "string", "description": "市场规模和增长趋势"},
        "competitors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "features": {"type": "array", "items": {"type": "string"}},
                    "pricing": {"type": "string"},
                    "weaknesses": {"type": "array", "items": {"type": "string"}},
                    "user_rating": {"type": "number"},
                },
                "required": ["name", "features", "weaknesses"],
            },
        },
        "user_pain_points": {"type": "array", "items": {"type": "string"}},
        "opportunity_summary": {"type": "string"},
        "data_sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["market_size", "competitors", "user_pain_points", "opportunity_summary"],
}

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "direction_recommended": {"type": "string"},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "market_opportunity_score": {"type": "number", "minimum": 0, "maximum": 100},
        "technical_feasibility_score": {"type": "number", "minimum": 0, "maximum": 100},
        "risks": {"type": "array", "items": {"type": "string"}},
        "monetization_potential": {"type": "string"},
    },
    "required": ["direction_recommended", "reasons", "market_opportunity_score"],
}

DESIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "architecture_overview": {"type": "string"},
        "modules": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "responsibility": {"type": "string"},
                    "dependencies": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "responsibility"],
            },
        },
        "tech_stack": {"type": "object"},
        "data_model": {"type": "string"},
    },
    "required": ["architecture_overview", "modules", "tech_stack"],
}
