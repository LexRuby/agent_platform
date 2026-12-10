"""Agent-scoped toolkit policies that avoid shipping unused schemas."""

import os
from typing import Any

from agentscope.tool import ToolGroup, Toolkit

_CLAIMS_PROMPT_MARKER = "你是「专利权利要求智能体」"
_BACKGROUND_PROMPT_MARKER = "你是「专利背景技术智能体」"
_ABSTRACT_PROMPT_MARKER = "你是「专利说明书摘要智能体」"
_FUSION_PROMPT_MARKER = "你是「专利方案融合评估智能体」"
_POLISH_PROMPT_MARKER = "你是「专利方案润色智能体」"
_REFERENCES_PROMPT_MARKER = "你是「专利参考文献校对智能体」"
_DEAI_PROMPT_MARKER = "你是「专利AI去除智能体」"
_EXTRACTION_PROFILE_MARKER = "agentforge-profile: patent-technology-extraction"
_ANALYSIS_PROFILE_MARKER = "agentforge-profile: patent-technology-analysis"
_BACKGROUND_EXCLUDED_TOOLS = {"Edit", "MultiEdit"}
_EXTRACTION_EXCLUDED_TOOLS = {
    "TaskCreate",
    "TaskList",
    "TaskGet",
    "TaskUpdate",
    "TeamCreate",
    "AgentCreate",
    "AgentInvite",
    "TeamDelete",
}
_CLAIMS_EXCLUDED_TOOLS = {
    "TaskCreate",
    "TaskList",
    "TaskGet",
    "TaskUpdate",
    "TeamCreate",
    "AgentCreate",
    "AgentInvite",
    "TeamDelete",
}


def is_single_case_claims_prompt(prompt: str) -> bool:
    return _CLAIMS_PROMPT_MARKER in prompt


def filter_toolkit_for_prompt(toolkit: Toolkit, prompt: str) -> Toolkit:
    """Remove only capabilities that cannot be part of a single claims case."""
    if os.environ.get("AGENTFORGE_CLAIMS_TOOL_POLICY") == "0":
        return toolkit
    if not is_single_case_claims_prompt(prompt):
        if any(marker in prompt for marker in (
            _BACKGROUND_PROMPT_MARKER,
            _ABSTRACT_PROMPT_MARKER,
            _FUSION_PROMPT_MARKER,
            _POLISH_PROMPT_MARKER,
            _REFERENCES_PROMPT_MARKER,
            _DEAI_PROMPT_MARKER,
        )):
            for group in toolkit.tool_groups:
                if group.name == "basic":
                    group.tools = [
                        tool for tool in group.tools
                        if tool.name not in _BACKGROUND_EXCLUDED_TOOLS
                    ]
        if _EXTRACTION_PROFILE_MARKER in prompt or _ANALYSIS_PROFILE_MARKER in prompt:
            for group in toolkit.tool_groups:
                if group.name == "basic":
                    group.tools = [
                        tool for tool in group.tools
                        if tool.name not in _EXTRACTION_EXCLUDED_TOOLS
                    ]
        return toolkit
    deferred = []
    for group in toolkit.tool_groups:
        if group.name != "basic":
            continue
        deferred = [tool for tool in group.tools if tool.name in _CLAIMS_EXCLUDED_TOOLS]
        group.tools = [tool for tool in group.tools if tool.name not in _CLAIMS_EXCLUDED_TOOLS]
    if deferred:
        toolkit.tool_groups.append(ToolGroup(
            name="orchestration_tools",
            description=(
                "仅在多案件批处理、主动建队或明确需要任务编排时激活；"
                "单案件权利要求写作不要使用。"
            ),
            tools=deferred,
        ))
    toolkit.builtin_meta_tool.tool.groups = toolkit.tool_groups
    return toolkit


def patch_tool_policy() -> None:
    """Apply prompt-scoped filtering after the official toolkit is assembled."""
    from agentscope.app._service import _chat

    original = _chat.get_toolkit
    if getattr(original, "_agentforge_tool_policy", False):
        return

    async def get_toolkit_with_policy(**kwargs: Any) -> Toolkit:
        toolkit = await original(**kwargs)
        agent_record = kwargs["agent_record"]
        prompt = getattr(getattr(agent_record, "data", None), "system_prompt", "") or ""
        return filter_toolkit_for_prompt(toolkit, prompt)

    setattr(get_toolkit_with_policy, "_agentforge_tool_policy", True)
    _chat.get_toolkit = get_toolkit_with_policy
