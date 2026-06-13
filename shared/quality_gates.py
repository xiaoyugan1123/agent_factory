"""Agent Factory - 质量闸门

根据 config/pipeline.yaml 中每个阶段声明的 quality_gates，对阶段产出
(StageResult) 做放行校验。只有全部闸门通过，阶段才允许推进到下一阶段。

取数策略（与设计确认）：
- 数值/布尔条件优先从 StageResult.metrics 读取；
- output_artifacts 声明的产物做存在性校验（需提供 stage_dir）。

闸门条件约定（pipeline.yaml 中每条 gate 是单键 dict）：
- min_X: N    -> metrics["X"] >= N （缺失视为 0，失败）
- max_X: N    -> metrics["X"] <= N （缺失视为 0，通过）
- X: true     -> metrics["X"] 为真；metrics 无此键且提供 stage_dir 时，
                 回退判断同名 artifact 文件是否存在
- human_approved: true -> 必须 metrics 中显式为真（人工确认语义）
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Any

import yaml

from .schemas import StageResult


@dataclass
class GateReport:
    """单个阶段的闸门校验结果"""
    stage: str
    passed: bool
    failures: list[str] = field(default_factory=list)  # 人类可读的未过原因
    checked: list[str] = field(default_factory=list)   # 已校验的闸门项名

    def summary(self) -> str:
        if self.passed:
            return f"[闸门通过] {self.stage}: {len(self.checked)} 项校验全部通过"
        return f"[闸门未通过] {self.stage}: " + "; ".join(self.failures)


# 需人工确认的特殊闸门键
_HUMAN_GATES = {"human_approved"}


class QualityGate:
    """质量闸门校验器"""

    def __init__(self, pipeline_config: str = "config/pipeline.yaml"):
        self.config_path = Path(pipeline_config)
        self._stages: dict[str, dict] = {}
        self.config_missing = False
        self._load()

    def _load(self):
        if not self.config_path.exists():
            self.config_missing = True
            return
        data = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        self._stages = data.get("stages", {}) or {}

    def gates_for(self, stage: str) -> list[dict]:
        """返回某阶段的 quality_gates 列表（无则空）"""
        return self._stages.get(stage, {}).get("quality_gates", []) or []

    def artifacts_for(self, stage: str) -> list[str]:
        """返回某阶段声明的 output_artifacts 列表"""
        return self._stages.get(stage, {}).get("output_artifacts", []) or []

    def check(
        self,
        stage: str,
        result: StageResult,
        stage_dir: Optional[Path] = None,
    ) -> GateReport:
        """对阶段结果做闸门校验"""
        report = GateReport(stage=stage, passed=True)

        # 配置缺失或该阶段无闸门 -> 放行
        gates = self.gates_for(stage)
        if self.config_missing:
            report.checked.append("(pipeline.yaml 缺失，跳过闸门)")
            return report

        metrics = result.metrics or {}

        for gate in gates:
            if not isinstance(gate, dict) or not gate:
                continue
            key, expected = next(iter(gate.items()))
            report.checked.append(key)
            self._check_one(key, expected, metrics, stage_dir, report)

        # output_artifacts 存在性校验（仅当提供 stage_dir）
        if stage_dir is not None:
            for pattern in self.artifacts_for(stage):
                self._check_artifact(pattern, stage_dir, report)

        report.passed = not report.failures
        return report

    def _check_one(
        self,
        key: str,
        expected: Any,
        metrics: dict,
        stage_dir: Optional[Path],
        report: GateReport,
    ):
        """校验单条闸门条件，失败则追加到 report.failures"""
        # 数值阈值：min_X / max_X
        if key.startswith("min_"):
            field_name = key[len("min_"):]
            actual = metrics.get(field_name, 0)
            if not _as_number(actual) >= _as_number(expected):
                report.failures.append(
                    f"{key}: 要求 >= {expected}，实际 {actual}"
                )
            return
        if key.startswith("max_"):
            field_name = key[len("max_"):]
            actual = metrics.get(field_name, 0)
            if not _as_number(actual) <= _as_number(expected):
                report.failures.append(
                    f"{key}: 要求 <= {expected}，实际 {actual}"
                )
            return

        # 人工确认类：必须 metrics 显式为真
        if key in _HUMAN_GATES:
            if not metrics.get(key):
                report.failures.append(f"{key}: 需人工确认（metrics 中未置为 true）")
            return

        # 布尔标志：metrics 为真即可；缺失则回退 artifact 文件存在性
        if isinstance(expected, bool):
            if key in metrics:
                if not metrics.get(key):
                    report.failures.append(f"{key}: 要求为 true，实际 {metrics.get(key)}")
            elif stage_dir is not None and (stage_dir / key).exists():
                pass  # 回退命中
            else:
                report.failures.append(f"{key}: 要求为 true，metrics 中缺失")
            return

        # 其它：直接比对相等
        if metrics.get(key) != expected:
            report.failures.append(
                f"{key}: 要求 {expected}，实际 {metrics.get(key)}"
            )

    def _check_artifact(self, pattern: str, stage_dir: Path, report: GateReport):
        """校验产物存在性。含 ** 的按目录下至少一个文件判断。"""
        if "**" in pattern or pattern.endswith("/"):
            # 形如 src/** 或 package/** -> 取首段目录
            top = pattern.split("/")[0]
            target = stage_dir / top
            has_file = target.is_dir() and any(p.is_file() for p in target.rglob("*"))
            if not has_file:
                report.failures.append(f"artifact 缺失: {pattern}（目录无文件）")
        else:
            if not (stage_dir / pattern).exists():
                report.failures.append(f"artifact 缺失: {pattern}")


def _as_number(value: Any) -> float:
    """尽力转数值，失败返回 0"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
