"""分析 Worker — 数据分析、方向建议、风险评估"""

from shared.schemas import ProjectTask, ANALYSIS_SCHEMA
from workers.base import BaseWorker


class AnalysisWorker(BaseWorker):
    stage = "analysis"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 数据分析与方向建议

## 项目
{task.product_idea}

## 上一阶段摘要
{task.previous_summary}

## 你的任务
1. 分析调研数据，量化市场机会
2. 给出具体的产品方向建议
3. 评估风险和可行性
4. 给出盈利模式建议

## 输出要求
将结果写入 result.json。
"""

    def result_schema(self) -> dict:
        return ANALYSIS_SCHEMA
