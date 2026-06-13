"""quality_gates.py 单元测试 — 闸门校验各模式"""

from pathlib import Path

import pytest

from shared.schemas import StageResult, Stage
from shared.quality_gates import QualityGate, GateReport


def _write_pipeline(tmp_path: Path, stages: dict) -> Path:
    """根据 dict 生成一个最小 pipeline.yaml，返回路径"""
    import yaml
    cfg = tmp_path / "pipeline.yaml"
    cfg.write_text(yaml.safe_dump({"stages": stages}, allow_unicode=True), encoding="utf-8")
    return cfg


def _result(stage: str, **metrics) -> StageResult:
    return StageResult(
        project_id="p1", stage=stage, status="success", metrics=metrics,
    )


class TestMinGate:
    def test_min_达标_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=5))
        assert report.passed
        assert "min_data_sources" in report.checked

    def test_min_不足_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=2))
        assert not report.passed
        assert any("min_data_sources" in f for f in report.failures)

    def test_min_metrics缺失_视为0失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_competitors": 5}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research"))  # 无 metrics
        assert not report.passed

    def test_min_边界相等_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=3))
        assert report.passed


class TestMaxGate:
    def test_max_未超_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "design": {"quality_gates": [{"max_modules": 10}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("design", _result("design", modules=8))
        assert report.passed

    def test_max_超限_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "design": {"quality_gates": [{"max_modules": 10}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("design", _result("design", modules=15))
        assert not report.passed


class TestBoolGate:
    def test_bool_metrics为真_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "analysis": {"quality_gates": [{"data_backed": True}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("analysis", _result("analysis", data_backed=True))
        assert report.passed

    def test_bool_metrics为假_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "analysis": {"quality_gates": [{"data_backed": True}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("analysis", _result("analysis", data_backed=False))
        assert not report.passed

    def test_bool_缺失且无stage_dir_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "analysis": {"quality_gates": [{"risk_identified": True}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("analysis", _result("analysis"))
        assert not report.passed

    def test_bool_缺失_回退artifact存在_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "analysis": {"quality_gates": [{"risk_identified": True}]}
        })
        gate = QualityGate(str(cfg))
        stage_dir = tmp_path / "stage"
        stage_dir.mkdir()
        (stage_dir / "risk_identified").write_text("x", encoding="utf-8")
        report = gate.check("analysis", _result("analysis"), stage_dir=stage_dir)
        assert report.passed


class TestHumanGate:
    def test_human_approved_未确认_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "release": {"quality_gates": [{"human_approved": True}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("release", _result("release"))
        assert not report.passed
        assert any("human_approved" in f for f in report.failures)

    def test_human_approved_显式确认_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "release": {"quality_gates": [{"human_approved": True}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("release", _result("release", human_approved=True))
        assert report.passed


class TestArtifactGate:
    def test_artifact_存在_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"output_artifacts": ["market_report.md"]}
        })
        gate = QualityGate(str(cfg))
        stage_dir = tmp_path / "stage"
        stage_dir.mkdir()
        (stage_dir / "market_report.md").write_text("x", encoding="utf-8")
        report = gate.check("research", _result("research"), stage_dir=stage_dir)
        assert report.passed

    def test_artifact_缺失_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"output_artifacts": ["market_report.md"]}
        })
        gate = QualityGate(str(cfg))
        stage_dir = tmp_path / "stage"
        stage_dir.mkdir()
        report = gate.check("research", _result("research"), stage_dir=stage_dir)
        assert not report.passed
        assert any("market_report.md" in f for f in report.failures)

    def test_artifact_glob_目录有文件_通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "develop": {"output_artifacts": ["src/**"]}
        })
        gate = QualityGate(str(cfg))
        stage_dir = tmp_path / "stage"
        (stage_dir / "src").mkdir(parents=True)
        (stage_dir / "src" / "main.py").write_text("print(1)", encoding="utf-8")
        report = gate.check("develop", _result("develop"), stage_dir=stage_dir)
        assert report.passed

    def test_artifact_glob_目录空_失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "develop": {"output_artifacts": ["src/**"]}
        })
        gate = QualityGate(str(cfg))
        stage_dir = tmp_path / "stage"
        stage_dir.mkdir()
        report = gate.check("develop", _result("develop"), stage_dir=stage_dir)
        assert not report.passed

    def test_artifact_无stage_dir_跳过校验(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"output_artifacts": ["market_report.md"]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research"))  # 不传 stage_dir
        assert report.passed


class TestMultipleAndEdgeCases:
    def test_多条件累积失败_不短路(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [
                {"min_data_sources": 3},
                {"min_competitors": 5},
            ]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=1, competitors=1))
        assert not report.passed
        assert len(report.failures) == 2

    def test_部分通过部分失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [
                {"min_data_sources": 3},
                {"min_competitors": 5},
            ]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=5, competitors=1))
        assert not report.passed
        assert len(report.failures) == 1

    def test_pipeline缺失_放行(self, tmp_path):
        gate = QualityGate(str(tmp_path / "不存在.yaml"))
        assert gate.config_missing
        report = gate.check("research", _result("research"))
        assert report.passed

    def test_阶段无闸门_放行(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {"research": {}})
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research"))
        assert report.passed

    def test_未知阶段_放行(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {"research": {"quality_gates": [{"min_x": 1}]}})
        gate = QualityGate(str(cfg))
        report = gate.check("unknown_stage", _result("unknown_stage"))
        assert report.passed

    def test_空gate条目_被跳过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{}, {"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        report = gate.check("research", _result("research", data_sources=5))
        assert report.passed
        # 空条目未计入 checked
        assert report.checked == ["min_data_sources"]

    def test_字符串相等闸门_匹配通过(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "design": {"quality_gates": [{"default_model_family": "claude"}]}
        })
        gate = QualityGate(str(cfg))
        ok = gate.check("design", _result("design", default_model_family="claude"))
        assert ok.passed
        bad = gate.check("design", _result("design", default_model_family="gpt"))
        assert not bad.passed

    def test_min_非数值metrics_视为0失败(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        # metrics 给了非数值字符串 -> _as_number 返回 0 -> 失败
        report = gate.check("research", _result("research", data_sources="很多"))
        assert not report.passed

    def test_gate_summary_文本(self, tmp_path):
        cfg = _write_pipeline(tmp_path, {
            "research": {"quality_gates": [{"min_data_sources": 3}]}
        })
        gate = QualityGate(str(cfg))
        ok = gate.check("research", _result("research", data_sources=5))
        assert "闸门通过" in ok.summary()
        bad = gate.check("research", _result("research", data_sources=1))
        assert "闸门未通过" in bad.summary()


class TestRealPipelineConfig:
    """对仓库真实 config/pipeline.yaml 做集成校验"""

    @pytest.fixture
    def real_gate(self) -> QualityGate:
        real_cfg = Path(__file__).parent.parent / "config" / "pipeline.yaml"
        return QualityGate(str(real_cfg))

    def test_真实配置可加载(self, real_gate):
        assert not real_gate.config_missing
        # research 阶段定义了 min_data_sources / min_competitors
        gates = real_gate.gates_for("research")
        assert gates

    def test_research_达标推进(self, real_gate, tmp_path):
        stage_dir = tmp_path / "research"
        stage_dir.mkdir()
        # 满足 min_data_sources>=3, min_competitors>=5，并提供产物
        for name in real_gate.artifacts_for("research"):
            (stage_dir / name).write_text("x", encoding="utf-8")
        result = _result("research", data_sources=4, competitors=6)
        report = real_gate.check("research", result, stage_dir=stage_dir)
        assert report.passed, report.failures

    def test_research_不达标拦截(self, real_gate):
        result = _result("research", data_sources=1, competitors=1)
        report = real_gate.check("research", result)
        assert not report.passed
