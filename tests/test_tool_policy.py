import json

import pytest

from agentscope.tool import ToolBase, ToolChunk, ToolGroup, Toolkit
from agentscope.message import TextBlock
from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.state import AgentState

from app.tool_policy import filter_toolkit_for_prompt


class _Tool(ToolBase):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.description = f"{name} description"
        self.input_schema = {"type": "object", "properties": {}}
        self.is_concurrency_safe = True
        self.is_read_only = True

    async def call(self, **kwargs):
        return ToolChunk(content=[TextBlock(text="ok")])

    async def check_permissions(self, tool_input, context):
        return PermissionDecision(behavior=PermissionBehavior.ALLOW)


def _toolkit():
    return Toolkit(
        tools=[
            _Tool("Read"),
            _Tool("search_patents"),
            _Tool("SolidifySkill"),
            _Tool("TaskCreate"),
            _Tool("TaskList"),
            _Tool("TaskGet"),
            _Tool("TaskUpdate"),
            _Tool("TeamCreate"),
            _Tool("AgentCreate"),
            _Tool("AgentInvite"),
            _Tool("TeamSay"),
            _Tool("TeamDelete"),
        ],
        tool_groups=[ToolGroup(
            name="schedule_tools",
            description="schedule",
            tools=[_Tool("ScheduleCreate")],
        )],
    )


@pytest.mark.asyncio
async def test_claims_defers_orchestration_tools_without_losing_them():
    toolkit = _toolkit()
    before = await toolkit.get_tool_schemas(
        groups=[group.name for group in toolkit.tool_groups if group.name != "basic"],
    )
    filtered = filter_toolkit_for_prompt(toolkit, "你是「专利权利要求智能体」")
    after = await filtered.get_tool_schemas()

    assert [group.name for group in filtered.tool_groups] == [
        "basic", "schedule_tools", "orchestration_tools",
    ]
    names = {schema["function"]["name"] for schema in after}
    assert names == {"Read", "search_patents", "SolidifySkill", "TeamSay", "reset_tools"}
    assert len(json.dumps(after)) < len(json.dumps(before)) * 0.75
    state = AgentState()
    await filtered.builtin_meta_tool.tool.call(
        _agent_state=state,
        orchestration_tools=True,
    )
    assert state.tool_context.activated_groups == ["orchestration_tools"]
    activated = await filtered.get_tool_schemas(
        groups=state.tool_context.activated_groups,
    )
    activated_names = {schema["function"]["name"] for schema in activated}
    assert {"TaskCreate", "TeamCreate", "TeamSay"} <= activated_names
    assert filtered.builtin_meta_tool.tool.groups is filtered.tool_groups


@pytest.mark.asyncio
async def test_policy_can_be_disabled_for_benchmark(monkeypatch):
    toolkit = _toolkit()
    monkeypatch.setenv("AGENTFORGE_CLAIMS_TOOL_POLICY", "0")
    filtered = filter_toolkit_for_prompt(toolkit, "你是「专利权利要求智能体」")
    assert filtered is toolkit
    assert len(filtered.tool_groups) == 2
    assert any(tool.name == "TaskCreate" for tool in filtered.tool_groups[0].tools)


@pytest.mark.asyncio
async def test_background_agent_cannot_enter_incremental_edit_loop():
    toolkit = _toolkit()
    toolkit.tool_groups[0].tools.append(_Tool("Edit"))

    filtered = filter_toolkit_for_prompt(toolkit, "你是「专利背景技术智能体」")

    assert all(tool.name != "Edit" for tool in filtered.tool_groups[0].tools)
    assert any(tool.name == "Read" for tool in filtered.tool_groups[0].tools)

    abstract = _toolkit()
    abstract.tool_groups[0].tools.append(_Tool("Edit"))
    filtered_abstract = filter_toolkit_for_prompt(abstract, "你是「专利说明书摘要智能体」")
    assert all(tool.name != "Edit" for tool in filtered_abstract.tool_groups[0].tools)

    fusion = _toolkit()
    fusion.tool_groups[0].tools.append(_Tool("Edit"))
    filtered_fusion = filter_toolkit_for_prompt(fusion, "你是「专利方案融合评估智能体」")
    assert all(tool.name != "Edit" for tool in filtered_fusion.tool_groups[0].tools)

    polish = _toolkit()
    polish.tool_groups[0].tools.append(_Tool("Edit"))
    filtered_polish = filter_toolkit_for_prompt(polish, "你是「专利方案润色智能体」")
    assert all(tool.name != "Edit" for tool in filtered_polish.tool_groups[0].tools)

    references = _toolkit()
    references.tool_groups[0].tools.append(_Tool("Edit"))
    filtered_references = filter_toolkit_for_prompt(references, "你是「专利参考文献校对智能体」")
    assert all(tool.name != "Edit" for tool in filtered_references.tool_groups[0].tools)

    deai = _toolkit()
    deai.tool_groups[0].tools.append(_Tool("Edit"))
    filtered_deai = filter_toolkit_for_prompt(deai, "你是「专利AI去除智能体」")
    assert all(tool.name != "Edit" for tool in filtered_deai.tool_groups[0].tools)


@pytest.mark.asyncio
async def test_extraction_agent_has_no_task_orchestration_tools():
    toolkit = _toolkit()

    filtered = filter_toolkit_for_prompt(
        toolkit, "agentforge-profile: patent-technology-extraction",
    )

    names = {tool.name for group in filtered.tool_groups for tool in group.tools}
    assert "TaskCreate" not in names
    assert "TeamCreate" not in names
    assert "Read" in names

    analysis = filter_toolkit_for_prompt(
        _toolkit(), "agentforge-profile: patent-technology-analysis",
    )
    analysis_names = {tool.name for group in analysis.tool_groups for tool in group.tools}
    assert "TaskCreate" not in analysis_names
    assert "TeamCreate" not in analysis_names


@pytest.mark.asyncio
async def test_other_agents_keep_the_complete_toolkit():
    toolkit = _toolkit()
    original_groups = toolkit.tool_groups.copy()
    original_tools = [tool for group in original_groups for tool in group.tools]

    filtered = filter_toolkit_for_prompt(toolkit, "普通智能体")

    assert filtered is toolkit
    assert filtered.tool_groups == original_groups
    assert [tool for group in filtered.tool_groups for tool in group.tools] == original_tools
