"""Agent Factory - Worker 基类

每个流水线阶段对应一个 Worker 子类，封装该阶段的：
- Claude Code 提示词构建 (build_prompt)
- 结构化输出 schema (result_schema)
- pipeline.yaml 元数据访问 (quality_gates / output_artifacts / retry_config)
"""

from pathlib import Path
from typing import Optional

import yaml

from shared.schemas import ProjectTask


class BaseWorker:
    """阶段 Worker 基类。子类必须声明 stage 类变量。"""

    stage: str = ""          # 所属阶段名称
    _config_cache: dict | None = None  # pipeline.yaml 缓存

    def __init__(self, pipeline_config: str = "config/pipeline.yaml"):
        self._pipeline_path = Path(pipeline_config)

    def build_prompt(self, task: ProjectTask) -> str:
        """构建该阶段的 Claude Code 执行提示。子类覆盖。"""
        return f"执行 {self.stage} 阶段任务。\n\n{task.product_idea}"

    def result_schema(self) -> Optional[dict]:
        """返回 JSON Schema 用于结构化输出。默认 None 表示自由文本。"""
        return None

    # ── pipeline.yaml 元数据 ──────────────────────────────

    @property
    def _stage_config(self) -> dict:
        """该阶段在 pipeline.yaml 中的配置片段（惰性加载+缓存）"""
        if self._config_cache is None:
            if self._pipeline_path.exists():
                data = yaml.safe_load(self._pipeline_path.read_text(encoding="utf-8")) or {}
                self._config_cache = data.get("stages", {}) or {}
            else:
                self._config_cache = {}
        return self._config_cache.get(self.stage, {}) or {}

    @property
    def quality_gates(self) -> list[dict]:
        return self._stage_config.get("quality_gates", []) or []

    @property
    def output_artifacts(self) -> list[str]:
        return self._stage_config.get("output_artifacts", []) or []

    @property
    def retry_config(self) -> dict:
        return self._stage_config.get("retry", {}) or {}
