"""发布 Worker — 打包构建、发布说明、上线建议"""

from shared.schemas import ProjectTask
from workers.base import BaseWorker


class ReleaseWorker(BaseWorker):
    stage = "release"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 发布准备

## 项目
{task.product_idea}

## 你的任务
1. 打包构建产物
2. 编写发布说明
3. 准备分发材料
4. 给出上线建议

## 输出要求
将结果写入 result.json。
"""
