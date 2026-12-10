"""Deterministic write-time contracts for patent deliverables."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .patent_quality_tools import _claim_blocks


_MARKDOWN_CONTRACTS = {
    "背景技术.md": (["背景技术", "现有技术", "兜底"], 800),
    "发明内容.md": (["发明内容", "第一方面", "第二方面", "有益效果"], 1500),
    "具体实施方式.md": (["具体实施方式", "实施例", "图1"], 2000),
    "去AI化.md": (["具体实施方式", "实施例", "图1"], 2000),
    "划界检索.md": (["D1", "特征覆盖", "竞争地位", "兜底"], 1000),
    "差异化独权骨架.md": (["其特征在于", "灰度", "R2", "兜底"], 1000),
    "上位概括.md": (["术语映射", "上位", "三层", "兜底"], 1000),
    "方案融合评估.md": (["Final_result", "冲突", "可专利性", "兜底"], 1000),
    "方案润色.md": (["Final_result", "自查", "兜底"], 1000),
    "参考文献校对.md": (["校对", "对比文件", "公开号", "兜底"], 500),
}


def _json_contract(name: str, content: str) -> list[str]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        return [f"JSON 不完整或格式错误：{exc.msg}（第 {exc.lineno} 行）"]
    if not isinstance(payload, dict):
        return ["JSON 顶层必须是对象"]
    if name not in {"技术信息提取.json", "技术方案分析.json"}:
        return []
    result = payload.get("result")
    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        return ["JSON 缺少非空 result 数组"]
    if name == "技术信息提取.json":
        required = {"pubid", "技术背景", "技术领域", "技术问题", "技术方法", "技术效果"}
        missing = sorted(required - set(result[0]))
        return [f"提取字段缺失：{', '.join(missing)}"] if missing else []
    record = result[0]
    issues = []
    if not payload.get("technical_domain"):
        issues.append("缺少 technical_domain")
    if not record.get("source_pubids") or not record.get("source_records"):
        issues.append("缺少 source_pubids 或 source_records")
    return issues


def _abstract_contract(content: str) -> list[str]:
    match = re.search(
        r"^#{1,6}\s*说明书摘要\s*\n+([\s\S]*?)(?=^#{1,6}\s*技术领域)",
        content,
        re.M,
    )
    if not match:
        return ["缺少“说明书摘要”或“技术领域”章节"]
    abstract = match.group(1).strip()
    length = len(re.sub(r"\s", "", abstract))
    if not 150 <= length <= 300:
        return [f"说明书摘要实测 {length} 字，必须为 150–300 字"]
    if "\n\n" in abstract:
        return ["说明书摘要必须为单段"]
    return []


def _claims_contract(content: str) -> list[str]:
    match = re.search(r"(?m)^1[.、]\s", content)
    if not match:
        return ["未识别到从 1 开始的权利要求正文"]
    body = content[match.start():]
    cut = re.search(r"(?m)^##\s*摘要附图|^---\s*$", body)
    if cut:
        body = body[:cut.start()]
    blocks = _claim_blocks(body)
    numbers = [number for number, _ in blocks]
    if not numbers:
        return ["权利要求正文为空"]
    if numbers != list(range(1, len(numbers) + 1)):
        return [f"权利要求编号不连续或重复：{numbers}"]
    if len(numbers) < 4:
        return ["权利要求保护体系不完整，至少需要独权与从权"]
    return []


def validate_delivery_content(relative_path: str, content: str) -> list[str]:
    """Return actionable delivery errors before a file is accepted as complete."""
    name = Path(relative_path).name
    if not isinstance(content, str) or not content.strip():
        return ["交付文件内容为空"]
    suffix = Path(name).suffix.lower()
    if suffix == ".json":
        return _json_contract(name, content)
    if name == "说明书摘要.md":
        return _abstract_contract(content)
    if name == "权利要求书.md":
        return _claims_contract(content)
    contract = _MARKDOWN_CONTRACTS.get(name)
    if not contract:
        return []
    required, minimum_chars = contract
    issues = [f"缺少必要内容：{term}" for term in required if term not in content]
    if len(content) < minimum_chars:
        issues.append(f"交付内容仅 {len(content)} 字符，疑似被截断")
    return issues
