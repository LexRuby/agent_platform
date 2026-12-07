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

import functools
import json
import re
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from .anysearch_tools import ANYSEARCH_DESCRIPTION, ANYSEARCH_TOOL_NAME
from .paper_writing_tools import PAPER_AGENT_PROFILE_MARKER
from .patent_quality_tools import patent_quality_tools
from .patent_figure_tools import has_patent_figure_profile, patent_figure_tool_specs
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
# 分配依据：专利写作流水线各阶段职责 + 领域专属方法论。
#
# 机械/化学领域大技能包（mechanical-patent-writer / chemistry-patent-writer）
# 已拆解为可单独调用的能力，避免整本方法论灌进单个写作小A：
#   - 基础能力（跨领域，随时可用）：patent-triz（TRIZ 创新）、
#     patent-pre-assessment（双预评估）、patent-functional-limitation
#     （功能性限定审查）、patent-figure-formula（公式图表，含机械附图规范）。
#   - 领域能力（条件触发，skill.json 带 ``domain`` 标记）：
#     patent-mechanical-drafting（机械结构撰写）、patent-chemistry-drafting
#     （化学组合物撰写）。
# 基础能力按岗位职责分发到各环节；领域能力仅在确认方案属于机械/化学方向时
# 由对应撰写环节读取（运行时指令据此区分「基础能力/领域能力」）。
# 原大包仅保留为全文参考（SKILL.full.md），不再整体注入任何写作小A。
PATENT_SKILL_ASSIGNMENTS: dict[str, list[str]] = {
    "专利撰写主理人": [
        "patent-disclosure",
        "patent-application",
        "patent-docket",
        "patent-distill",
        "patent-exam-policy",
        "ai-copyright",
        "patent-oa",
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
        "patent-triz",
    ],
    "专利权利要求智能体": [
        "patent-application",
        "patent-chart",
        "patent-disclosure",
        "patent-pre-assessment",
        "patent-functional-limitation",
        "patent-mechanical-drafting",
        "patent-chemistry-drafting",
    ],
    "专利说明书摘要智能体": [
        "patent-application",
        "patent-disclosure",
    ],
    "专利发明内容智能体": [
        "patent-application",
        "patent-disclosure",
        "patent-mechanical-drafting",
        "patent-chemistry-drafting",
    ],
    "专利具体实施方式智能体": [
        "patent-application",
        "patent-disclosure",
        "patent-mechanical-drafting",
        "patent-chemistry-drafting",
    ],
    "专利背景技术智能体": [
        "patent-application",
        "patent-biblio-search",
        "patent-reader",
        "patent-mechanical-drafting",
        "patent-chemistry-drafting",
    ],
    "专利划界检索智能体": [
        "patent-delineation-search",
        "patent-biblio-search",
        "patent-reader",
        "patent-map",
        "patent-pre-assessment",
    ],
    "专利差异化独权骨架智能体": [
        "patent-differentiation-skeleton",
        "patent-reader",
        "patent-chart",
        "patent-functional-limitation",
    ],
    "专利上位概括智能体": [
        "patent-generalization",
        "patent-application",
    ],
    "专利方案融合评估智能体": [
        "patent-solution-fusion",
        "patent-disclosure",
        "patent-triz",
        "patent-pre-assessment",
    ],
    "专利方案润色智能体": [
        "patent-solution-polish",
        "patent-disclosure",
    ],
    "专利参考文献校对智能体": [
        "patent-reference-proofread",
        "patent-application",
        "patent-biblio-search",
    ],
    "专利公式图表智能体": [
        "patent-figure-formula",
        "patent-disclosure",
        "patent-application",
    ],
    "专利AI去除智能体": [
        "patent-ai-removal",
        "ai-copyright",
    ],
}

# 全部专利技能目录 id（含未被分配的 patent-oa 等）。用于在
# list_skills 里把「专利技能」与「技能中心/固化的其他技能」区分开，
# 按 agent 只暴露其分配的专利技能，避免无关技能挤占上下文、分散注意力。
PATENT_SKILL_IDS: frozenset[str] = frozenset(
    p.name for p in _PATENT_SKILLS_DIR.iterdir() if p.is_dir()
)

_FRONTMATTER_RE = re.compile(r"^---\n.*?\n---\n?", re.DOTALL)


@functools.lru_cache(maxsize=None)
def _runtime_skill_name(skill_id: str) -> str:
    """SKILL.md frontmatter 的 ``name``（运行时 Skill 工具可见名）。

    与目录 id 不同（如 chemistry-patent-writer → patent-writer），
    agent 用 Skill 工具读全文时填的是这个名字。解析失败回退目录 id。
    """
    doc_path = _PATENT_SKILLS_DIR / skill_id / "SKILL.md"
    try:
        import frontmatter

        meta = frontmatter.loads(doc_path.read_text(encoding="utf-8"))
        name = meta.get("name")
        if name:
            return str(name)
    except Exception:  # noqa: BLE001 — 解析失败按目录 id 兜底
        pass
    return skill_id


def patent_skill_directive(agent_name: str | None) -> str:
    """给 agent 生成「你的专属技能」运行时注入段。

    返回空串表示该 agent 无专利技能分配。内容只列 name/description
    （渐进式披露），并指引用 Skill 工具按需读全文。

    区分基础能力与领域能力：带 ``domain`` 标记的技能是「领域技能」，
    仅在确认方案属于该技术领域（机械/化学）时读取；基础能力按岗位职责
    随时可用。
    """
    if not agent_name:
        return ""
    ids = PATENT_SKILL_ASSIGNMENTS.get(agent_name)
    if not ids:
        return ""
    base_lines: list[str] = []
    domain_lines: list[str] = []
    for skill_id in ids:
        card = _read_registered_skill(skill_id)
        if card is None:
            continue
        line = f"- {card.name}（Skill 名：`{_runtime_skill_name(skill_id)}`）：{card.description}"
        if card.domain:
            domain_lines.append(line)
        else:
            base_lines.append(line)
    if not base_lines and not domain_lines:
        return ""
    sections: list[str] = []
    if base_lines:
        sections.append(
            "基础能力（与岗位职责对应，随时可用）：\n" + "\n".join(base_lines)
        )
    if domain_lines:
        sections.append(
            "领域能力（条件触发）：仅当确认技术方案属于对应技术领域"
            "（机械/化学）时才用 `Skill` 工具读取并遵循，非该领域则跳过：\n"
            + "\n".join(domain_lines)
        )
    return (
        "\n\n## 你的专属技能（专利写作）\n"
        "系统已为你装配以下与岗位职责一一对应的专属技能。开始任务前，"
        "先用 `Skill` 工具读取与当前任务相关的技能全文（填入上面标注的 "
        "Skill 名），并严格遵循其中的方法论、步骤与模板，不要凭记忆即兴发挥；"
        "与当前任务无关的技能无需读取，以免浪费步骤：\n" + "\n\n".join(sections)
    )


_PATENT_SKILL_DIRECTIVE_MARKER = "## 你的专属技能（专利写作）"


def filter_agent_skills(skills: list, agent_name: str | None) -> list:
    """按 agent 名过滤技能清单（供 workspace.list_skills 调用）。

    - 非专利技能（技能中心安装 / SolidifySkill 固化的）一律保留；
    - 专利技能只保留分配给该 agent 的那几个，避免 13 个全暴露造成
      <agent-skills> 上下文噪音、分散注意力；
    - ``agent_name`` 无法解析时返回原清单（向后兼容，不过滤）。
    """
    if not agent_name:
        return skills
    ids = PATENT_SKILL_ASSIGNMENTS.get(agent_name)
    if ids is None:
        # 非专利 agent：不暴露任何专利技能（seed 全量灌进分区，但只
        # 在清单层面过滤，不影响其他技能）。
        allowed: set[str] = set()
    else:
        allowed = {_runtime_skill_name(sid) for sid in ids}
    all_patent = {_runtime_skill_name(sid) for sid in PATENT_SKILL_IDS}
    return [
        s for s in skills
        if s.name not in all_patent or s.name in allowed
    ]


class AgentSkill(BaseModel):
    """右侧「技能」tab 的单条技能/能力。"""

    id: str
    name: str
    description: str
    markdown: str | None = None
    tags: list[str] = []
    source: str  # "registered"（注册技能包） | "builtin"（内置能力）
    category: str
    domain: str | None = None  # 领域技能标记（"mechanical"/"chemistry"），用于条件调用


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
        domain=meta.get("domain"),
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
        if has_patent_figure_profile(prompt):
            for tool_name, description in patent_figure_tool_specs():
                out.append(AgentSkill(
                    id=tool_name,
                    name=tool_name,
                    description=description,
                    source="builtin",
                    category="附图与文档生成",
                ))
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


# ── 运行时技能指令注入 ──────────────────────────────────────────────
#
# 技能包 seed 到工作区后，<agent-skills> 清单只列 name+description，agent
# 未必会主动读。这里在 ChatService 组装 Agent 的最后一环，按 agent 名把
# 「你的专属技能」指令注入 system_prompt（幂等、不污染存储的提示词原文），
# 让每个专利小A明确知道自己有哪些技能、该用 Skill 工具读哪个。
# 与 skill_solidify.patch_runtime_sop 同理，必须在 create_app **之前**
# 包装，否则 ChatService.__init__ 固化的类引用不会生效。

def apply_patent_skill_directive(
    system_prompt: str | None,
    agent_name: str | None,
) -> str | None:
    """纯函数：无专属技能分配或已注入则原样返回；否则追加技能指令段。"""
    if not system_prompt:
        return system_prompt
    if _PATENT_SKILL_DIRECTIVE_MARKER in system_prompt:
        return system_prompt
    directive = patent_skill_directive(agent_name)
    if not directive:
        return system_prompt
    return system_prompt.rstrip() + directive


_patent_skill_agent_cls = None


def patch_runtime_patent_skills(base_cls: type | None = None) -> type | None:
    """包装挂载点为按 agent 名注入专利技能指令的薄包装类。

    与 patch_runtime_sop 相同的挂载语义：``base_cls=None`` 时 patch
    官方 ``_chat.Agent``；显式传入时包装并返回（create_app 用
    ``custom_agent_cls=`` 的部署必须走这条）。幂等。
    """
    if base_cls is None:
        from agentscope.app._service import _chat

        if getattr(_chat.Agent, "_agentforge_patent_skill_injected", False):
            return _chat.Agent
        target = _chat.Agent
    else:
        if getattr(base_cls, "_agentforge_patent_skill_injected", False):
            return base_cls
        target = base_cls

    class PatentSkillAgent(target):
        """按 agent 名追加「你的专属技能」指令（幂等）。"""

        _agentforge_patent_skill_injected = True

        def __init__(self, *, name=None, system_prompt=None, **kwargs):
            super().__init__(
                name=name,
                system_prompt=apply_patent_skill_directive(system_prompt, name),
                **kwargs,
            )

    if base_cls is None:
        from agentscope.app._service import _chat

        _chat.Agent = PatentSkillAgent  # type: ignore[assignment]
    global _patent_skill_agent_cls  # noqa: PLW0603
    _patent_skill_agent_cls = PatentSkillAgent
    return PatentSkillAgent
