"""调研 Worker — 市场调研、竞品分析、用户画像"""

from shared.schemas import ProjectTask, RESEARCH_SCHEMA
from workers.base import BaseWorker


class ResearchWorker(BaseWorker):
    stage = "research"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 市场调研任务

## 项目
{task.product_idea}

## 你的任务
1. 搜索该产品的市场规模和增长趋势
2. 找出至少 5 个竞品，分析各自的功能、定价、弱点
3. 识别目标用户的痛点
4. 给出机会总结

## 输出要求
将结果写入 result.json，格式遵循 StageResult schema，包含完整的市场调研报告。
"""

    def result_schema(self) -> dict:
        return RESEARCH_SCHEMA
