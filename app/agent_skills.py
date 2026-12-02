"""Agent 级技能注册与查看（2026-12-02）。

背景：专利写作小A（及主理人）按 profile 标识自动装配了检索/质量等工具，
但这些是"能力"，右侧「技能」tab 看不到；同时 upgrade_pro 收集了一批
专利写作 SKILL 包，需要注册到对应 agent 并能在 UI 只读浏览。

设计：
- 技能包：``patent_skills/<技能 id>/skill.json + SKILL.md``（与官方
  SKILL.md frontmatter 同源，id 即目录名）。
- 分配：``PATENT_SKILL_ASSIGNMENTS`` 按 **agent 名**（专利写作智能体
  名字稳定、id 为运行时 UUID）映射到技能 id 列表；一个技能可配多个 agent。
- 端点：``GET /agent/{agent_id}/skills`` 返回该 agent 的「已注册技能
  （含正文 markdown）+ 内置能力（profile 工具）」统一清单，供前端只读展示。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from .anysearch_tools import ANYSEARCH_DESCRIPTION, ANYSEARCH_TOOL_NAME
from .paper_writing_tools import PAPER_AGENT_PROFILE_MARKER
from .patent_quality_tools import patent_quality_tools
from .patent_search_tools import (
    PATENT_AGENT_PROFILE_MARKER,
    PATENT_ANALYSIS_PROFILE_MARKER,
    _DEFAULT_TOOL_NAMES,
    _tool_specs,
)

agent_skills_router = APIRouter(tags=["agent-skills"])

_BASE_DIR = Path(__file__).resolve().parent.parent
_PATENT_SKILLS_DIR = _BASE_DIR / "patent_skills"

# agent 名 → 技能 id 列表（一个技能可分配给多个 agent）。
# 分配依据：专利写作流水线各阶段职责（见 2026-12-02 分配说明）。
PATENT_SKILL_ASSIGNMENTS: dict[str, list[str]] = {
    "专利撰写主理人": [
        "patent-disclosure",
        "patent-application",
        "patent-docket",
        "patent-distill",
        "patent-exam-policy",
        "ai-copyright",
    ],
    "专利技术信息提取智能体": [
        "patent-disclosure",
        "patent-reader",
        "patent-distill",
    ],
    "专利技术方案分析智能体": [
        "patent-biblio-search",
        "patent-reader",
        "patent-chart",
        "patent-map",
    ],
    "专利权利要求智能体": [
        "patent-application",
        "patent-chart",
        "patent-disclosure",
    ],
    "专利说明书摘要智能体": [
        "patent-application",
        "patent-disclosure",
    ],
    "专利发明内容智能体": [
        "patent-application",
        "chemistry-patent-writer",
        "patent-disclosure",
    ],
    "专利具体实施方式智能体": [
        "patent-application",
        "mechanical-patent-writer",
        "patent-disclosure",
    ],
    "专利背景技术智能体": [
        "patent-application",
        "patent-biblio-search",
        "patent-reader",
    ],
}

_FRONTMATTER_RE = re.compile(r"^---\n.*?\n---\n?", re.DOTALL)


class AgentSkill(BaseModel):
    """右侧「技能」tab 的单条技能/能力。"""

    id: str
    name: str
    description: str
    markdown: str | None = None
    tags: list[str] = []
    source: str  # "registered"（注册技能包） | "builtin"（内置能力）
    category: str


class AgentSkillsResponse(BaseModel):
    agent_id: str
    agent_name: str
    skills: list[AgentSkill]
    notes: list[str] = []


_storage = None


def init_agent_skills(storage) -> None:
    global _storage
    _storage = storage


def _strip_frontmatter(markdown: str) -> str:
    """去掉 SKILL.md 的 YAML frontmatter，只留正文（与官方 Skill.markdown 一致）。"""
    return _FRONTMATTER_RE.sub("", markdown).lstrip()


def _read_registered_skill(skill_id: str) -> AgentSkill | None:
    """读一个注册技能包（skill.json + SKILL.md）。缺元数据返回 None。"""
    skill_dir = _PATENT_SKILLS_DIR / skill_id
    card_path = skill_dir / "skill.json"
    if not card_path.exists():
        return None
    try:
        meta = json.loads(card_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    doc_path = skill_dir / "SKILL.md"
    markdown = None
    if doc_path.exists():
        try:
            markdown = _strip_frontmatter(doc_path.read_text(encoding="utf-8"))
        except OSError:
            markdown = None
    return AgentSkill(
        id=skill_id,
        name=meta.get("display_name") or meta.get("name") or skill_id,
        description=meta.get("description", ""),
        markdown=markdown,
        tags=[t for t in meta.get("tags", []) if isinstance(t, str)],
        source="registered",
        category="专利技能",
    )


def _builtin_skills(prompt: str) -> list[AgentSkill]:
    """按 profile 标识推导 agent 已有的内置能力（工具），作为技能展示。"""
    out: list[AgentSkill] = [
        AgentSkill(
            id="SolidifySkill",
            name="技能沉淀 SolidifySkill",
            description="把验证有效的方法固化为可复用技能",
            source="builtin",
            category="技能沉淀",
        ),
    ]
    is_patent = any(
        marker in prompt
        for marker in (PATENT_AGENT_PROFILE_MARKER, PATENT_ANALYSIS_PROFILE_MARKER)
    )
    is_paper = PAPER_AGENT_PROFILE_MARKER in prompt

    if is_patent:
        specs = _tool_specs()
        for tool_name in _DEFAULT_TOOL_NAMES:
            out.append(
                AgentSkill(
                    id=tool_name,
                    name=tool_name,
                    description=specs[tool_name]["description"],
                    source="builtin",
                    category="专利与期刊检索",
                ),
            )
        for tool in patent_quality_tools():
            out.append(
                AgentSkill(
                    id=tool.name,
                    name=tool.name,
                    description=tool.description,
                    source="builtin",
                    category="专利质量检查",
                ),
            )
        if PATENT_ANALYSIS_PROFILE_MARKER in prompt:
            out.append(
                AgentSkill(
                    id=ANYSEARCH_TOOL_NAME,
                    name=ANYSEARCH_TOOL_NAME,
                    description=ANYSEARCH_DESCRIPTION,
                    source="builtin",
                    category="联网检索",
                ),
            )

    if is_paper:
        specs = _tool_specs()
        out.append(
            AgentSkill(
                id="search_journals",
                name="search_journals",
                description=specs["search_journals"]["description"],
                source="builtin",
                category="学术与联网检索",
            ),
        )
        out.append(
            AgentSkill(
                id=ANYSEARCH_TOOL_NAME,
                name=ANYSEARCH_TOOL_NAME,
                description=ANYSEARCH_DESCRIPTION,
                source="builtin",
                category="学术与联网检索",
            ),
        )
    return out


@agent_skills_router.get(
    "/agent/{agent_id}/skills",
    response_model=AgentSkillsResponse,
)
async def get_agent_skills(
    agent_id: str,
    x_user_id: str = Header(..., alias="X-User-ID"),
) -> AgentSkillsResponse:
    if _storage is None:
        raise HTTPException(503, "storage 未初始化")
    agent = await _storage.get_agent(x_user_id, agent_id)
    if agent is None:
        raise HTTPException(404, "未找到该智能体或无权查看")

    name = agent.data.name
    prompt = agent.data.system_prompt or ""

    skills: list[AgentSkill] = []
    for skill_id in PATENT_SKILL_ASSIGNMENTS.get(name, []):
        skill = _read_registered_skill(skill_id)
        if skill is not None:
            skills.append(skill)
    skills.extend(_builtin_skills(prompt))

    return AgentSkillsResponse(
        agent_id=agent_id,
        agent_name=name,
        skills=skills,
        notes=["按 agent 名称匹配分配；仅浏览，不支持编辑。"],
    )
