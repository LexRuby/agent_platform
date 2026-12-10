from __future__ import annotations

import json

from app.delivery_contracts import validate_delivery_content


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
