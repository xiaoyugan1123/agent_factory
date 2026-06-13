"""测试 Worker — 测试执行、安全审查、质量报告"""

from shared.schemas import ProjectTask
from workers.base import BaseWorker


class TestingWorker(BaseWorker):
    __test__ = False  # 防止 pytest 误收集
    stage = "test"

    def build_prompt(self, task: ProjectTask) -> str:
        return f"""# 测试与审查

## 项目
{task.product_idea}

## 你的任务
1. 运行 /code-review 检查代码质量
2. 运行 /security-review 检查安全漏洞
3. 编写并运行测试用例
4. 汇总测试报告

## 输出要求
将结果写入 result.json。
"""
