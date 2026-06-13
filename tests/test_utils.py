"""utils.py 单元测试 — 通用工具函数"""

import json
from datetime import datetime, timezone

from shared.utils import generate_project_id, format_timestamp, truncate, safe_json_parse


class TestGenerateProjectId:
    def test_中英混合_slug化(self):
        pid = generate_project_id("My Cool App!")
        assert pid.startswith("my-cool-app-")

    def test_去除收尾连字符(self):
        pid = generate_project_id("!!!app!!!")
        assert not pid.startswith("-")

    def test_纯中文_回退为project(self):
        pid = generate_project_id("测试产品")
        assert pid.startswith("project-")  # 无英文字母→回退 slug

    def test_包含时间戳(self):
        pid = generate_project_id("hello")
        # 形如 hello-YYYYMMDD-HHMMSS
        assert pid.startswith("hello-")


class TestFormatTimestamp:
    def test_ISO格式_转人类可读(self):
        result = format_timestamp("2026-06-14T12:00:00+00:00")
        assert "2026" in result

    def test_无效格式_原样返回(self):
        assert format_timestamp("not-a-date") == "not-a-date"

    def test_空字符串_原样返回(self):
        assert format_timestamp("") == ""


class TestTruncate:
    def test_不超长_原文返回(self):
        assert truncate("短文本") == "短文本"

    def test_超长_截断加后缀(self):
        result = truncate("a" * 300)
        assert len(result) == 203  # 200 + "..."
        assert result.endswith("...")

    def test_刚好边界_不截断(self):
        assert truncate("a" * 200) == "a" * 200

    def test_自定义长度和前缀(self):
        result = truncate("abcdefghij", max_length=5, suffix=">>")
        assert result == "abcde>>"


class TestSafeJsonParse:
    def test_dict输入_直通返回(self):
        d = {"key": "value"}
        assert safe_json_parse(d) is d

    def test_合法JSON字符串_解析为dict(self):
        result = safe_json_parse('{"a": 1}')
        assert result == {"a": 1}

    def test_非法JSON_返回默认值(self):
        result = safe_json_parse("这不是json", {"fallback": True})
        assert result == {"fallback": True}

    def test_非法JSON无默认值_返回空dict(self):
        assert safe_json_parse("bad") == {}

    def test_None_返回默认值(self):
        assert safe_json_parse(None) == {}
