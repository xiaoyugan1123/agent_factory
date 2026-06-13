"""Agent Factory - Worker 模块

提供 Worker 注册表：根据阶段名或 pipeline.yaml 的动态引用实例化 Worker。
"""

import importlib
from pathlib import Path

from workers.base import BaseWorker

# 阶段 → (模块, 类名) 硬编码注册表（快速查找，不依赖 pipeline.yaml）
_REGISTRY: dict[str, tuple[str, str]] = {
    "research": ("workers.research", "ResearchWorker"),
    "analysis": ("workers.analysis", "AnalysisWorker"),
    "design":   ("workers.design",   "DesignWorker"),
    "develop":  ("workers.develop",  "DevelopWorker"),
    "test":     ("workers.test",     "TestingWorker"),
    "release":  ("workers.release",  "ReleaseWorker"),
}


def get_worker(stage: str, pipeline_config: str = "config/pipeline.yaml") -> BaseWorker:
    """根据阶段名返回对应 Worker 实例。

    优先使用硬编码注册表（快），回退为 pipeline.yaml 动态加载。
    """
    info = _REGISTRY.get(stage)
    if info is not None:
        module_name, class_name = info
    else:
        # 回退：尝试从 pipeline.yaml 动态解析（兼容自定义阶段）
        import yaml
        cfg_path = Path(pipeline_config)
        if not cfg_path.exists():
            raise ValueError(f"未知阶段 '{stage}'，且 pipeline.yaml 不存在")
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        stage_cfg = (data.get("stages", {}) or {}).get(stage)
        if not stage_cfg:
            raise ValueError(f"阶段 '{stage}' 未在 pipeline.yaml 中定义")
        worker_path = stage_cfg.get("worker", "")
        if not worker_path:
            raise ValueError(f"阶段 '{stage}' 未配置 worker 字段")
        module_name, class_name = worker_path.rsplit(".", 1)

    mod = importlib.import_module(module_name)
    worker_cls = getattr(mod, class_name)
    return worker_cls(pipeline_config=pipeline_config)
