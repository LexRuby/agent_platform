from dataclasses import dataclass

import pytest

from app import agent_capabilities as capabilities
from app.patent_search_tools import PATENT_AGENT_PROFILE_MARKER, PATENT_ANALYSIS_PROFILE_MARKER
from app.paper_writing_tools import PAPER_AGENT_PROFILE_MARKER


@dataclass
class _Data:
    name: str
    system_prompt: str


@dataclass
class _Agent:
    data: _Data


class _Storage:
    def __init__(self, prompt: str):
        self.agent = _Agent(_Data("测试小A", prompt))

    async def get_agent(self, user_id, agent_id):
        return self.agent if user_id == "alice" and agent_id == "a1" else None


@pytest.mark.asyncio
async def test_patent_agent_capabilities_are_visible():
    capabilities.init_agent_capabilities(
        _Storage(PATENT_AGENT_PROFILE_MARKER),
    )
    response = await capabilities.get_agent_capabilities("a1", "alice")
    body = response.model_dump()
    names = {
        tool["name"]
        for group in body["groups"]
        for tool in group["tools"]
    }
    assert {"Read", "search_patents", "get_patent_details", "check_claim_support"} <= names
    assert body["web_search_enabled"] is False
    assert any("提取配置不装检索工具" in note for note in body["notes"])


@pytest.mark.asyncio
async def test_single_case_claims_hide_unused_planning_tools():
    capabilities.init_agent_capabilities(_Storage(
        f"{PATENT_AGENT_PROFILE_MARKER}\n你是「专利权利要求智能体」",
    ))
    response = await capabilities.get_agent_capabilities("a1", "alice")
    body = response.model_dump()
    names = {
        tool["name"]
        for group in body["groups"]
        for tool in group["tools"]
    }
    assert "Read" in names and "search_patents" in names
    assert {"TaskCreate", "TaskList", "TaskGet", "TaskUpdate"} <= names
    planning = next(group for group in body["groups"] if group["id"] == "planning")
    assert planning["tools"][0]["source"] == "按需激活"
    assert any("需要时可激活" in note for note in body["notes"])


@pytest.mark.asyncio
async def test_patent_analysis_capabilities_enable_web_search():
    capabilities.init_agent_capabilities(_Storage(PATENT_ANALYSIS_PROFILE_MARKER))
    response = await capabilities.get_agent_capabilities("a1", "alice")
    body = response.model_dump()
    names = {
        tool["name"]
        for group in body["groups"]
        for tool in group["tools"]
    }
    assert {
        "search_patents", "get_patent_details", "search_journals",
        "check_claim_support", "anysearch_search",
    } <= names
    assert body["web_search_enabled"] is True


@pytest.mark.asyncio
async def test_capabilities_do_not_cross_accounts():
    capabilities.init_agent_capabilities(_Storage(PATENT_AGENT_PROFILE_MARKER))
    with pytest.raises(Exception) as exc:
        await capabilities.get_agent_capabilities("a1", "bob")
    assert getattr(exc.value, "status_code", None) == 404


@pytest.mark.asyncio
async def test_paper_agent_journal_search_is_visible():
    capabilities.init_agent_capabilities(
        _Storage(PAPER_AGENT_PROFILE_MARKER),
    )
    response = await capabilities.get_agent_capabilities("a1", "alice")
    body = response.model_dump()
    names = {
        tool["name"]
        for group in body["groups"]
        for tool in group["tools"]
    }
    assert {"search_journals", "anysearch_search"} <= names
    assert "check_claim_support" not in names
    assert body["web_search_enabled"] is True
    assert any("期刊检索" in note for note in body["notes"])
