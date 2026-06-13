"""Agent Factory - 通用工具函数"""

import re
from datetime import datetime, timezone


def generate_project_id(product_name: str) -> str:
    """根据产品名称生成项目 ID（slug + 时间戳）

    例: "My Cool App!" → "my-cool-app-20260614-120000"
    """
    slug = re.sub(r"[^a-zA-Z0-9]", "-", product_name.lower()).strip("-") or "project"
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{slug}-{timestamp}"


def format_timestamp(iso_string: str, fmt: str = "%Y-%m-%d %H:%M") -> str:
    """将 ISO 时间字符串格式化为人类可读形式"""
    try:
        dt = datetime.fromisoformat(iso_string)
        return dt.strftime(fmt)
    except (ValueError, TypeError):
        return iso_string


def truncate(text: str, max_length: int = 200, suffix: str = "...") -> str:
    """截断字符串，保留前 max_length 个字符"""
    if len(text) <= max_length:
        return text
    return text[:max_length] + suffix


def safe_json_parse(data: str | dict, default: dict | None = None) -> dict:
    """安全解析 JSON 字符串，失败返回默认值"""
    if isinstance(data, dict):
        return data
    if isinstance(data, str):
        import json
        try:
            return json.loads(data)
        except (json.JSONDecodeError, TypeError):
            pass
    return default if default is not None else {}
