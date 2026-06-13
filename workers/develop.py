"""开发 Worker — 编码实现、文档编写"""

from shared.schemas import ProjectTask
from workers.base import BaseWorker


class DevelopWorker(BaseWorker):
    stage = "develop"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 代码开发

## 项目
{task.product_idea}

## 设计文档
{task.previous_summary}

## 你的任务
1. 根据设计文档编写代码
2. 创建完整的项目结构
3. 编写 README 和使用说明

## 输出要求
代码放在项目 src/ 目录下。
"""
