"""设计 Worker — 架构设计、技术选型、数据建模"""

from shared.schemas import ProjectTask, DESIGN_SCHEMA
from workers.base import BaseWorker


class DesignWorker(BaseWorker):
    stage = "design"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 技术方案设计

## 项目
{task.product_idea}

## 分析结论
{task.previous_summary}

## 你的任务
1. 设计系统架构
2. 选择技术栈
3. 划分功能模块
4. 设计数据流

## 输出要求
将结果写入 result.json。
"""

    def result_schema(self) -> dict:
        return DESIGN_SCHEMA
