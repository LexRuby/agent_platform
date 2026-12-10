from __future__ import annotations

import json

from types import SimpleNamespace

import pytest
from agentscope.message import Msg, TextBlock

from app.delivery_contracts import (
    normalize_json_response,
    patch_json_contract_agent,
    patch_json_contract_storage,
    validate_delivery_content,
)


def _json_result(name: str) -> dict:
    common = {"pubid": "CASE-1", "技术背景": "", "技术领域": "测试", "技术问题": "", "技术方法": "步骤", "技术效果": ""}
    if name == "技术信息提取.json":
        return {"result": [common]}
    return {
        "technical_domain": "algorithm",
        "result": [{
            "source_pubids": ["CASE-1"],
            "source_records": [common],
        }],
    }


def test_json_delivery_is_complete_for_both_agent_contracts():
    for name in ("技术信息提取.json", "技术方案分析.json"):
        assert validate_delivery_content(name, json.dumps(_json_result(name), ensure_ascii=False)) == []


def test_truncated_json_is_rejected_with_actionable_error():
    issues = validate_delivery_content("技术方案分析.json", '{"result": [{"source_pubids":')

    assert issues
    assert "JSON 不完整或格式错误" in issues[0]


def test_analysis_requires_source_traceability():
    payload = _json_result("技术方案分析.json")
    payload["result"][0]["source_records"] = []

    issues = validate_delivery_content("技术方案分析.json", json.dumps(payload))

    assert issues == ["缺少 source_pubids 或 source_records"]


def test_skeleton_requires_all_delivery_sections():
    content = "其特征在于 灰度 R2 兜底" + "完整正文" * 400

    assert validate_delivery_content("差异化独权骨架.md", content) == []
    assert validate_delivery_content("差异化独权骨架.md", content.replace("R2", "")) == ["缺少必要内容：R2"]


def test_abstract_measures_actual_text_and_accepts_heading_variants():
    abstract = "本发明公开了一种测试方法，通过采集、处理与反馈形成闭环。" * 8
    content = f"# 说明书摘要\n\n{abstract}\n\n## 技术领域\n\n测试领域。"

    assert validate_delivery_content("说明书摘要.md", content) == []
    too_long = content.replace("技术领域", "技术领域", 1).replace(abstract, abstract * 2)
    assert any("150–300" in issue for issue in validate_delivery_content("说明书摘要.md", too_long))


def test_claims_ignores_numbered_appendices():
    content = """# 权利要求书

1. 一种测试方法，包括采集和处理。

2. 根据权利要求1所述的方法，还包括反馈。

3. 一种测试装置，用于执行所述方法。

4. 一种计算机可读存储介质，存储实现所述方法的程序。

---

## 其他说明

1. 这是附录编号，不是另一项权利要求。
"""

    assert validate_delivery_content("权利要求书.md", content) == []
    duplicated = content.replace("2. 根据权利要求1", "1. 根据权利要求1")
    assert any("编号不连续或重复" in issue for issue in validate_delivery_content("权利要求书.md", duplicated))


def test_unrelated_workspace_files_are_not_blocked():
    assert validate_delivery_content("notes.md", "任意普通笔记") == []
    assert validate_delivery_content("draft.txt", "") != []


@pytest.mark.parametrize("wrapper", [
    "plain",
    "fence",
    "commentary",
])
def test_json_response_normalization_preserves_payload(wrapper):
    text = json.dumps({"result": [{"pubid": "CASE-1"}]}, ensure_ascii=False)
    if wrapper == "fence":
        text = f"```json\n{text}\n```"
    elif wrapper == "commentary":
        text = f"```json\n{text}\n```\n附加解释"

    normalized = normalize_json_response(text)

    assert json.loads(normalized)["result"][0]["pubid"] == "CASE-1"


def test_invalid_json_response_is_not_silently_changed():
    text = "没有可解析的 JSON"

    assert normalize_json_response(text) == text


@pytest.mark.asyncio
async def test_json_contract_agent_normalizes_only_target_agents():
    payload = json.dumps({"result": [{"pubid": "CASE-1"}]})

    class Base:
        def __init__(self, system_prompt=""):
            self.system_prompt = system_prompt

        async def reply_stream(self, inputs=None):
            yield Msg(
                name="agent",
                role="assistant",
                content=[TextBlock(text=f"```json\n{payload}\n```")],
            )

    target_cls = patch_json_contract_agent(Base)
    target = target_cls(system_prompt="agentforge-profile: patent-technology-analysis")
    target_events = [event async for event in target.reply_stream()]
    assert json.loads(target_events[0].content[0].text)["result"][0]["pubid"] == "CASE-1"

    other = target_cls(system_prompt="普通助手")
    other_events = [event async for event in other.reply_stream()]
    assert other_events[0].content[0].text.startswith("```json")


@pytest.mark.asyncio
async def test_json_contract_storage_normalizes_persisted_history():
    payload = json.dumps({"result": [{"pubid": "CASE-1"}]})

    class Storage:
        def __init__(self):
            self.messages = []

            class Client:
                async def get(self, key):
                    return json.dumps({"agent_id": "a1"})

            self._client = Client()

        async def get_agent(self, user_id, agent_id):
            return SimpleNamespace(data=SimpleNamespace(
                system_prompt="agentforge-profile: patent-technology-analysis",
            ))

        async def upsert_message(self, user_id, session_id, msg):
            self.messages.append(msg)

    storage = Storage()
    patch_json_contract_storage(storage)
    message = Msg(
        name="agent",
        role="assistant",
        content=[TextBlock(text=f"```json\n{payload}\n```\n额外说明")],
    )

    await storage.upsert_message("u1", "s1", message)

    assert json.loads(storage.messages[0].content[0].text)["result"][0]["pubid"] == "CASE-1"


def test_extraction_missing_fields_must_remain_empty():
    payload = _json_result("技术信息提取.json")
    payload["result"][0]["missing_fields"] = ["技术效果"]
    payload["result"][0]["技术效果"] = "原文未明确陈述"

    issues = validate_delivery_content("技术信息提取.json", json.dumps(payload, ensure_ascii=False))

    assert issues == ["missing_fields 中的字段必须留空：技术效果"]
