#!/usr/bin/env python3
"""Agent Factory - 主调度器

职责：
1. 监控队列，将任务分发给 Claude Code 执行
2. 收集执行结果，推进项目到下一阶段
3. 处理重试、失败和死信
4. 提供 Dashboard 数据

使用方式：
    python workers/scheduler.py                    # 交互模式（逐个处理）
    python workers/scheduler.py --watch            # 守护模式（持续轮询）
    python workers/scheduler.py --project-id X     # 只处理指定项目
"""

import argparse
import subprocess
import sys
import time
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

# 添加项目根目录到 Python 路径
sys.path.insert(0, str(Path(__file__).parent.parent))

from shared.schemas import ProjectTask, StageResult, Stage, TaskStatus, ProjectConfig
from shared.storage import ProjectStore, QueueStore, KnowledgeBase
from shared.quality_gates import QualityGate
from workers import get_worker


class AgentFactoryScheduler:
    """主编排器 — Claude Code 的指挥官"""

    PIPELINE = [s.value for s in Stage]

    def __init__(self, root_dir: str = None):
        if root_dir is None:
            root_dir = str(Path(__file__).parent.parent)
        self.root = Path(root_dir)
        self.store = ProjectStore(str(self.root / "projects"))
        self.queue = QueueStore(str(self.root / "queues"))
        self.kb = KnowledgeBase(str(self.root / "knowledge"))
        self.gate = QualityGate(str(self.root / "config" / "pipeline.yaml"))
        self._worker_cache: dict[str, object] = {}

    def create_project(self, product_name: str, product_description: str, **kwargs) -> str:
        """创建新项目并推入调研队列"""
        project_id = self._generate_id(product_name)
        config = ProjectConfig(
            product_name=product_name,
            product_description=product_description,
            **kwargs,
        )

        task = ProjectTask(
            project_id=project_id,
            stage=Stage.RESEARCH.value,
            product_idea=product_description,
            config=config.__dict__ if hasattr(config, '__dict__') else dict(config),
        )

        self.store.init_project(task)
        self.queue.enqueue(Stage.RESEARCH.value, task)

        print(f"[✓] 项目已创建: {project_id}")
        print(f"    名称: {product_name}")
        print(f"    阶段: research (已入队)")
        return project_id

    def _generate_id(self, name: str) -> str:
        """生成项目 ID"""
        import re
        slug = re.sub(r'[^a-zA-Z0-9]', '-', name.lower()).strip('-')
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        return f"{slug}-{timestamp}"

    def process_stage(self, project_id: str = None, stage: str = None) -> StageResult:
        """处理单个阶段任务"""
        if project_id and stage:
            # 指定项目指定阶段：重新入队
            state = self.store.load_state(project_id)
            if state:
                task = ProjectTask(
                    project_id=project_id,
                    stage=stage,
                    product_idea=state.product_description,
                    previous_summary=state.stages.get(
                        Stage(stage).prev().value, {}
                    ).get("summary", ""),
                )
                self.queue.enqueue(stage, task)
            else:
                raise ValueError(f"项目不存在: {project_id}")

        # 从队列取任务
        for s in self.PIPELINE:
            task = self.queue.dequeue(s)
            if task:
                print(f"\n{'='*60}")
                print(f"[▶] 处理任务: {task.project_id} / {task.stage}")
                print(f"{'='*60}")

                result = self._execute_via_claude(task)
                result = self._apply_quality_gate(task, result)
                result = self._apply_retry(task, result)
                result = self._check_budget(task, result)
                self.store.update_stage(task.project_id, result)
                return result

        print("[i] 所有队列为空，无待处理任务")
        return None

    def _apply_quality_gate(self, task: ProjectTask, result: StageResult) -> StageResult:
        """对成功结果做质量闸门校验。未通过则阻止推进并标记 needs_review。"""
        if result.status != "success":
            return result

        stage_dir = self.store.get_project_dir(task.project_id) / task.stage
        report = self.gate.check(result.stage, result, stage_dir=stage_dir)

        if not report.passed:
            result.status = "needs_review"
            result.next_stage = ""  # 阻止推进到下一阶段
            result.errors.extend(report.failures)
            print(f"   [⚠] {report.summary()}")
            print(f"   [i] 阶段标记为 needs_review，需人工复核后才能推进")
        else:
            print(f"   [✓] {report.summary()}")

        return result

    def _apply_retry(self, task: ProjectTask, result: StageResult) -> StageResult:
        """对失败结果做重试或移入死信队列。needs_review 不触发重试。"""
        if result.status == "needs_review":
            return result  # 人工复核，不自动重试

        if result.status != "failed":
            return result

        if task.retry_count < task.max_retries:
            task.retry_count += 1
            backoff = self._backoff_for(task.stage)
            task.not_before = (
                datetime.now(timezone.utc) + timedelta(seconds=backoff)
            ).isoformat()
            self.queue.enqueue(task.stage, task)
            msg = f"[自动重试 {task.retry_count}/{task.max_retries}] backoff={backoff}s"
            result.errors.append(msg)
            print(f"   [↻] {msg}")
        else:
            self.queue.dead_letter(task, "; ".join(result.errors))
            result.errors.append("重试次数已耗尽，已移入死信队列")
            print(f"   [✗] 重试次数已耗尽 ({task.retry_count}/{task.max_retries})，已移入死信队列")

        return result

    def _check_budget(self, task: ProjectTask, result: StageResult) -> StageResult:
        """检查 Token 预算：累计用量超限则阻止推进"""
        if result.status != "success":
            return result
        if not result.next_stage:
            return result  # 末阶段不检查

        state = self.store.load_state(task.project_id)
        if not state:
            return result

        budget = task.config.get("budget_tokens", 500000)

        # 累计所有阶段的 token 用量（包括当前阶段）
        total = result.metrics.get("tokens_used", 0)
        for s_info in state.stages.values():
            total += s_info.get("metrics", {}).get("tokens_used", 0)

        if total > budget:
            result.status = "needs_review"
            result.next_stage = ""
            result.errors.append(
                f"Token 预算超标: 累计 {total} > 预算 {budget}，需人工复核"
            )
            print(f"   [⚠] Token 预算超标 ({total}/{budget}) → 阻止推进")

        return result

    def _backoff_for(self, stage: str) -> int:
        """从 Worker 或 pipeline.yaml 取该阶段的 retry.backoff，默认 60s"""
        try:
            return self._get_worker(stage).retry_config.get("backoff", 60)
        except Exception:
            stage_cfg = self.gate._stages.get(stage, {}) or {}
            retry_cfg = stage_cfg.get("retry", {}) or {}
            return retry_cfg.get("backoff", 60)

    def resume_project(self, project_id: str, action: str = "approve"):
        """恢复 needs_review 阶段：approve（审批放行推进）或 rerun（重新入队执行）"""
        state = self.store.load_state(project_id)
        if not state:
            raise ValueError(f"项目不存在: {project_id}")

        current = state.current_stage
        stage_info = state.stages.get(current, {})
        if stage_info.get("status") != "needs_review":
            raise ValueError(
                f"阶段 {current} 状态为 {stage_info.get('status')}，"
                f"只有 needs_review 阶段可以恢复"
            )

        if action == "approve":
            result = StageResult(
                project_id=project_id,
                stage=current,
                status="success",
                summary=(stage_info.get("summary") or "") + "\n[人工审批放行]",
                next_stage=Stage(current).next().value if Stage(current).next() else "",
                recommendations=["人工审批放行，闸门条件已覆盖"],
            )
            self.store.update_stage(project_id, result)
            print(f"[✓] {project_id}: {current} 人工审批通过 → {result.next_stage or '完成'}")

        elif action == "rerun":
            task = ProjectTask(
                project_id=project_id,
                stage=current,
                product_idea=state.product_description,
                previous_summary=stage_info.get("summary", ""),
                retry_count=0,
            )
            self.queue.enqueue(current, task)
            # 更新进度标记为 pending
            stage_info["status"] = "pending"
            state.stages[current] = stage_info
            self.store.save_state(project_id, state)
            print(f"[✓] {project_id}: {current} 已重新入队等待执行")
        else:
            raise ValueError(f"未知操作: {action}，仅支持 approve / rerun")

    def _execute_via_claude(self, task: ProjectTask) -> StageResult:
        """通过 Claude Code 执行一个阶段任务

        这是核心调度逻辑。当前实现依赖用户在 Claude Code 会话中
        手动执行（或通过 headless 模式）。
        """

        # 准备上下文
        project_dir = self.store.get_project_dir(task.project_id)
        stage_dir = project_dir / task.stage
        stage_dir.mkdir(parents=True, exist_ok=True)

        # 写入任务文件（供 Claude 读取）
        task_file = stage_dir / "task.json"
        task_file.write_text(task.to_json(), encoding="utf-8")

        # 写入上下文提示
        prompt_file = stage_dir / "prompt.md"
        prompt = self._build_stage_prompt(task)
        prompt_file.write_text(prompt, encoding="utf-8")

        print(f"   任务文件: {task_file}")
        print(f"   提示文件: {prompt_file}")
        print(f"   ─────────────────────────────")
        print(f"   [i] 请在 Claude Code 中执行以下操作：")
        print(f"   ")
        print(f"   1. 阅读 {prompt_file}")
        print(f"   2. 执行 {task.stage} 阶段任务")
        print(f"   3. 将结果写入 {stage_dir / 'result.json'}")
        print(f"   ")
        print(f"   结果格式: StageResult JSON")
        print(f"   ─────────────────────────────")

        # 尝试自动执行（如果 claude CLI 可用）
        try:
            result = self._auto_execute(task, prompt_file, stage_dir)
            if result:
                return result
        except Exception as e:
            print(f"   [!] 自动执行失败: {e}")

        # 交互模式：等待用户完成并确认
        input("\n   完成后按 Enter 继续...")

        result_file = stage_dir / "result.json"
        if result_file.exists():
            return StageResult.from_json(result_file.read_text(encoding="utf-8"))
        else:
            return StageResult(
                project_id=task.project_id,
                stage=task.stage,
                status="failed",
                errors=["用户未提供结果文件"],
            )

    def _auto_execute(self, task: ProjectTask, prompt_file: Path, stage_dir: Path) -> StageResult:
        """尝试通过 claude CLI headless 模式自动执行"""
        prompt = prompt_file.read_text(encoding="utf-8")

        # 检查 claude CLI 是否可用
        try:
            result = subprocess.run(
                ["claude", "--version"],
                capture_output=True,
                timeout=5,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None

        print("   [i] 尝试 Claude Code headless 模式...")

        try:
            proc = subprocess.run(
                ["claude", "--print", prompt],
                capture_output=True,
                text=True,
                timeout=600,  # 10 分钟
                cwd=str(self.root),
            )

            # Claude 的回复写入结果文件
            result_file = stage_dir / "result.json"
            if result_file.exists():
                return StageResult.from_json(result_file.read_text(encoding="utf-8"))

            # 如果 Claude 直接输出了结果
            if proc.stdout:
                # 尝试从 stdout 提取 JSON
                return StageResult(
                    project_id=task.project_id,
                    stage=task.stage,
                    status="success",
                    summary=proc.stdout[:2000],
                    next_stage=Stage(task.stage).next().value if Stage(task.stage).next() else "",
                    artifacts=[str(p) for p in stage_dir.rglob("*") if p.is_file()],
                )

        except subprocess.TimeoutExpired:
            print("   [!] Claude Code 执行超时")

        return None

    def _get_worker(self, stage: str):
        """获取阶段对应 Worker（带缓存）"""
        if stage not in self._worker_cache:
            pipeline = str(self.root / "config" / "pipeline.yaml")
            self._worker_cache[stage] = get_worker(stage, pipeline_config=pipeline)
        return self._worker_cache[stage]

    def _build_stage_prompt(self, task: ProjectTask) -> str:
        """为每个阶段构建 Claude Code 提示（优先用 Worker，回退到硬编码）"""
        try:
            worker = self._get_worker(task.stage)
            base = worker.build_prompt(task)
            # 注入存储路径（Worker 不依赖 ProjectStore）
            result_path = self.store.get_project_dir(task.project_id) / task.stage / "result.json"
            return base + f"\n\n> 结果写入: `{result_path}`"
        except Exception:
            pass  # Worker 不可用时走硬编码回退
        return self._build_stage_prompt_fallback(task)

    def _build_stage_prompt_fallback(self, task: ProjectTask) -> str:
        """硬编码回退提示（Worker 不可用时使用）"""
        prompts = {
            Stage.RESEARCH.value: f"""# 市场调研任务

## 项目
{task.product_idea}

## 你的任务
1. 搜索该产品的市场规模和增长趋势
2. 找出至少 5 个竞品，分析各自的功能、定价、弱点
3. 识别目标用户的痛点
4. 给出机会总结

## 输出要求
将结果写入 `{self.store.get_project_dir(task.project_id) / task.stage / 'result.json'}`
格式遵循 StageResult schema，包含完整的市场调研报告。
""",
            Stage.ANALYSIS.value: f"""# 数据分析与方向建议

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
将结果写入对应的 result.json。
""",
            Stage.DESIGN.value: f"""# 技术方案设计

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
将结果写入对应的 result.json。
""",
            Stage.DEVELOP.value: f"""# 代码开发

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
""",
            Stage.TEST.value: f"""# 测试与审查

## 项目
{task.product_idea}

## 你的任务
1. 运行 /code-review 检查代码质量
2. 运行 /security-review 检查安全漏洞
3. 编写并运行测试用例
4. 汇总测试报告

## 输出要求
将结果写入对应的 result.json。
""",
            Stage.RELEASE.value: f"""# 发布准备

## 项目
{task.product_idea}

## 你的任务
1. 打包构建产物
2. 编写发布说明
3. 准备分发材料
4. 给出上线建议

## 输出要求
将结果写入对应的 result.json。
""",
        }

        return prompts.get(task.stage, f"执行 {task.stage} 阶段任务。\n\n{task.product_idea}")

    def run_loop(self, interval: int = 10):
        """持续轮询模式"""
        print(f"[▶] 启动守护模式，轮询间隔: {interval}s")
        print(f"    按 Ctrl+C 停止\n")

        try:
            while True:
                result = self.process_stage()
                if result:
                    print(f"[✓] {result.project_id}: {result.stage} → {result.status}")
                    if result.next_stage:
                        print(f"    → 下一阶段: {result.next_stage}")
                time.sleep(interval)
        except KeyboardInterrupt:
            print("\n[i] 调度器已停止")

    def dashboard(self) -> str:
        """生成仪表盘数据"""
        projects = self.store.list_projects()
        queues = self.queue.all_depths()

        lines = [
            "=" * 60,
            "  Agent Factory Dashboard",
            "=" * 60,
            "",
            "## 队列状态",
        ]
        for stage, depth in queues.items():
            bar = "█" * min(depth, 20)
            lines.append(f"  {stage:12} [{depth:3}] {bar}")

        lines.extend([
            "",
            "## 项目状态",
            f"  活跃项目: {len([p for p in projects if p['status'] == 'active'])}",
        ])
        for p in projects[:10]:
            status_icon = {"active": "●", "completed": "✓", "failed": "✗"}.get(p["status"], "?")
            lines.append(f"  {status_icon} {p['name']:30} [{p['stage']}] {p['updated'][:19]}")

        return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Agent Factory Scheduler")
    parser.add_argument("--watch", "-w", action="store_true", help="守护模式，持续轮询")
    parser.add_argument("--interval", "-i", type=int, default=10, help="轮询间隔（秒）")
    parser.add_argument("--project-id", "-p", type=str, help="处理指定项目")
    parser.add_argument("--stage", "-s", type=str, help="处理指定阶段")
    parser.add_argument("--create", "-c", nargs=2, metavar=("NAME", "DESC"),
                        help="创建新项目")
    parser.add_argument("--resume", "-r", type=str, metavar="ID",
                        help="恢复 needs_review 项目")
    parser.add_argument("--action", choices=["approve", "rerun"], default="approve",
                        help="approve(审批放行，默认) / rerun(重新执行)")
    parser.add_argument("--dashboard", "-d", action="store_true", help="显示仪表盘")

    args = parser.parse_args()
    scheduler = AgentFactoryScheduler()

    if args.dashboard:
        print(scheduler.dashboard())
    elif args.create:
        scheduler.create_project(args.create[0], args.create[1])
    elif args.resume:
        scheduler.resume_project(args.resume, args.action)
    elif args.watch:
        scheduler.run_loop(args.interval)
    elif args.project_id:
        scheduler.process_stage(args.project_id, args.stage)
    else:
        # 默认：处理一个任务
        result = scheduler.process_stage()
        if result:
            print(scheduler.dashboard())


if __name__ == "__main__":
    main()
