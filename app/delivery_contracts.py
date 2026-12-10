"""Deterministic write-time contracts for patent deliverables."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from agentscope.message import Msg, TextBlock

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
        if missing:
            return [f"提取字段缺失：{', '.join(missing)}"]
        inconsistent = sorted(
            field for field in result[0].get("missing_fields") or []
            if str(result[0].get(field) or "").strip()
        )
        return [f"missing_fields 中的字段必须留空：{', '.join(inconsistent)}"] if inconsistent else []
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


_JSON_PROFILE_MARKERS = (
    "agentforge-profile: patent-technology-extraction",
    "agentforge-profile: patent-technology-analysis",
)


def normalize_json_response(text: str) -> str:
    """Remove presentation-only wrappers when a strict JSON payload is recoverable."""
    stripped = text.strip()
    try:
        json.loads(stripped)
        return stripped
    except json.JSONDecodeError:
        pass
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", stripped, re.I):
        candidate = match.group(1).strip()
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            continue
    start = stripped.find("{")
    if start >= 0:
        try:
            payload, end = json.JSONDecoder().raw_decode(stripped[start:])
            json.dumps(payload)
            return stripped[start:start + end].strip()
        except json.JSONDecodeError:
            pass
    return text


def patch_json_contract_agent(base_cls: type) -> type:
    """Normalize final JSON messages without changing other agents' output."""
    if getattr(base_cls, "_agentforge_json_contract", False):
        return base_cls

    class JsonContractAgent(base_cls):
        _agentforge_json_contract = True

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            prompt = str(kwargs.get("system_prompt") or "")
            self._agentforge_strict_json = any(marker in prompt for marker in _JSON_PROFILE_MARKERS)
            super().__init__(*args, **kwargs)

        async def reply_stream(self, inputs=None, *args: Any, **kwargs: Any):
            async for event in super().reply_stream(inputs, *args, **kwargs):
                if self._agentforge_strict_json and isinstance(event, Msg) and event.role == "assistant":
                    event = event.model_copy(deep=True)
                    normalized_blocks = []
                    for block in event.content:
                        if isinstance(block, TextBlock):
                            normalized = normalize_json_response(block.text)
                            if normalized != block.text:
                                block = block.model_copy(update={"text": normalized})
                            normalized_blocks.append(block)
                    event.content = normalized_blocks
                yield event

    return JsonContractAgent


def patch_json_contract_storage(storage: Any) -> None:
    """Normalize persisted strict-JSON replies before history APIs read them."""
    original = type(storage).upsert_message
    if getattr(original, "_agentforge_json_contract_storage", False):
        return

    async def normalized_upsert(self: Any, user_id: str, session_id: str, msg: Any) -> None:
        try:
            raw = await self._client.get(f"agentscope:user:{user_id}:session:{session_id}")
            session = json.loads(raw) if raw else {}
            agent_id = session.get("agent_id") or ""
            agent = await self.get_agent(user_id, agent_id) if agent_id else None
            prompt = getattr(getattr(agent, "data", None), "system_prompt", "") or ""
            if (
                any(marker in prompt for marker in _JSON_PROFILE_MARKERS)
                and getattr(msg, "role", None) == "assistant"
            ):
                msg = msg.model_copy(deep=True)
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        block.text = normalize_json_response(block.text)
        except Exception:
            # Storage inspection must never replace the original chat operation.
            pass
        await original(self, user_id, session_id, msg)

    normalized_upsert._agentforge_json_contract_storage = True
    type(storage).upsert_message = normalized_upsert
