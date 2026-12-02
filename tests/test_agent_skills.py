"""agent 级技能注册与查看（app/agent_skills.py）测试。"""

import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import agent_skills as ask
from app.agent_skills import (
    PATENT_SKILL_ASSIGNMENTS,
    _builtin_skills,
    _read_registered_skill,
    _runtime_skill_name,
    _strip_frontmatter,
    apply_patent_skill_directive,
    filter_agent_skills,
    patent_skill_directive,
)


@dataclass
class _AgentData:
    name: str
    system_prompt: str


@dataclass
class _Record:
    data: _AgentData


class _Storage:
    def __init__(self, agent=None):
        self.agent = agent

    async def get_agent(self, user_id, agent_id):
        return self.agent


def _prompt(marker: str | None) -> str:
    return marker or "普通助手"


# ---------------------------------------------------------------- frontmatter

class TestStripFrontmatter:
    def test_removes_frontmatter(self):
        md = "---\nname: x\ndescription: d\n---\n\n# 正文\n内容"
        assert _strip_frontmatter(md) == "# 正文\n内容"

    def test_no_frontmatter_passthrough(self):
        assert _strip_frontmatter("# 纯正文") == "# 纯正文"


# ---------------------------------------------------------------- 技能包读取

class TestReadRegisteredSkill:
    def test_reads_card_and_markdown(self):
        skill = _read_registered_skill("patent-disclosure")
        assert skill is not None
        assert skill.name == "交底书撰写"
        assert skill.description
        assert skill.markdown and "frontmatter" not in skill.markdown[:20]
        assert skill.source == "registered"

    def test_unknown_skill_returns_none(self):
        assert _read_registered_skill("不存在的技能") is None


# ---------------------------------------------------------------- 分配配置

class TestAssignments:
    def test_all_agents_have_assignments(self):
        assert set(PATENT_SKILL_ASSIGNMENTS) == {
            "专利撰写主理人",
            "专利技术信息提取智能体",
            "专利技术方案分析智能体",
            "专利权利要求智能体",
            "专利说明书摘要智能体",
            "专利发明内容智能体",
            "专利具体实施方式智能体",
            "专利背景技术智能体",
            "专利划界检索智能体",
            "专利差异化独权骨架智能体",
            "专利上位概括智能体",
            "专利方案融合评估智能体",
            "专利方案润色智能体",
            "专利参考文献校对智能体",
            "专利公式图表智能体",
            "专利AI去除智能体",
        }

    def test_assigned_skills_are_loadable_size(self):
        """分配的技能核心版 SKILL.md 必须足够小（< 50KB），避免读整篇拖垮一轮。

        领域大技能包已压缩成 10~15KB 核心版（全文备份在 SKILL.full.md），
        因此可以安全派给写作小A；这里用大小上限守住「可加载」约束。
        """
        for agent, ids in PATENT_SKILL_ASSIGNMENTS.items():
            for skill_id in ids:
                md = ask._PATENT_SKILLS_DIR / skill_id / "SKILL.md"
                assert md.exists(), f"{skill_id} 缺 SKILL.md"
                assert md.stat().st_size < 50_000, (
                    f"{skill_id} 的 SKILL.md 过大（{md.stat().st_size}B）"
                )

    def test_every_assigned_skill_exists_on_disk(self):
        """分配引用的技能 id 都必须在 patent_skills/ 里真实存在。"""
        for agent, ids in PATENT_SKILL_ASSIGNMENTS.items():
            for skill_id in ids:
                assert (ask._PATENT_SKILLS_DIR / skill_id / "skill.json").exists(), (
                    f"{agent} 分配的 {skill_id} 缺 skill.json"
                )

    def test_a_skill_can_be_shared_across_agents(self):
        """同一技能可分配给多个 agent（核心约束）。"""
        owners = set()
        for agent, ids in PATENT_SKILL_ASSIGNMENTS.items():
            if "patent-disclosure" in ids:
                owners.add(agent)
        assert len(owners) > 1


# ---------------------------------------------------------------- 内置能力

class TestBuiltinSkills:
    def test_patent_drafting_gets_search_and_quality(self):
        skills = _builtin_skills(
            ask.PATENT_AGENT_PROFILE_MARKER,
        )
        ids = [s.id for s in skills]
        assert "SolidifySkill" in ids
        assert {"search_patents", "get_patent_details", "search_journals"} <= set(ids)
        assert any("validate_claim_structure" == s.id for s in skills)
        assert all(s.source == "builtin" for s in skills)

    def test_regular_agent_only_solidify(self):
        skills = _builtin_skills("普通助手")
        assert [s.id for s in skills] == ["SolidifySkill"]

    def test_analysis_agent_gets_web_search(self):
        skills = _builtin_skills(ask.PATENT_ANALYSIS_PROFILE_MARKER)
        assert "anysearch_search" in [s.id for s in skills]


# ---------------------------------------------------------------- 端点

class TestEndpoint:
    def test_returns_registered_and_builtin(self):
        storage = _Storage(
            _Record(_AgentData("专利权利要求智能体", ask.PATENT_AGENT_PROFILE_MARKER)),
        )
        ask.init_agent_skills(storage)
        resp = asyncio.run(
            ask.get_agent_skills(agent_id="a1", x_user_id="u1"),
        )
        assert resp.agent_name == "专利权利要求智能体"
        registered = [s for s in resp.skills if s.source == "registered"]
        builtin = [s for s in resp.skills if s.source == "builtin"]
        # 注册：基础撰写 + 预评估/功能性限定审查 + 机械/化学领域能力
        assert {s.id for s in registered} == {
            "patent-application", "patent-chart", "patent-disclosure",
            "patent-pre-assessment", "patent-functional-limitation",
            "patent-mechanical-drafting", "patent-chemistry-drafting",
        }
        assert "SolidifySkill" in {s.id for s in builtin}
        assert "search_patents" in {s.id for s in builtin}

    def test_regular_agent_has_no_registered_skills(self):
        storage = _Storage(_Record(_AgentData("普通小A", "普通助手")))
        ask.init_agent_skills(storage)
        resp = asyncio.run(ask.get_agent_skills(agent_id="a2", x_user_id="u1"))
        assert [s for s in resp.skills if s.source == "registered"] == []
        assert [s.id for s in resp.skills] == ["SolidifySkill"]

    def test_missing_agent_404(self):
        ask.init_agent_skills(_Storage(None))
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            asyncio.run(ask.get_agent_skills(agent_id="nope", x_user_id="u1"))
        assert exc.value.status_code == 404


# ---------------------------------------------------------------- 运行时注入

class TestRuntimeSkillName:
    def test_maps_dir_id_to_frontmatter_name(self):
        assert _runtime_skill_name("chemistry-patent-writer") == "patent-writer"
        assert _runtime_skill_name("patent-biblio-search") == "patent-search"
        assert _runtime_skill_name("ai-copyright") == "AI-Copyright-Skill"

    def test_unchanged_id_falls_back_to_itself(self):
        assert _runtime_skill_name("patent-application") == "patent-application"
        assert _runtime_skill_name("不存在的技能") == "不存在的技能"


class TestFilterAgentSkills:
    def _skills(self, names):
        return [SimpleNamespace(name=n) for n in names]

    def test_patent_agent_keeps_assigned_plus_non_patent(self):
        names = ["patent-application", "patent-search", "my-custom-skill"]
        out = filter_agent_skills(self._skills(names), "专利权利要求智能体")
        # 权利要求只分配 patent-application（不含 patent-search）
        assert [s.name for s in out] == ["patent-application", "my-custom-skill"]

    def test_non_patent_agent_drops_all_patent_skills(self):
        names = ["patent-application", "patent-search", "my-custom-skill"]
        out = filter_agent_skills(self._skills(names), "普通小A")
        assert [s.name for s in out] == ["my-custom-skill"]

    def test_unknown_agent_keeps_everything(self):
        names = ["patent-application", "my-custom-skill"]
        assert [s.name for s in filter_agent_skills(self._skills(names), None)] == names


class TestPatentSkillDirective:
    def test_patent_agent_gets_directive_with_skill_names(self):
        text = patent_skill_directive("专利权利要求智能体")
        assert "Skill" in text
        assert "patent-application" in text
        assert "patent-chart" in text
        assert "patent-disclosure" in text
        # 不该混入未分配技能
        assert "patent-search" not in text

    def test_non_patent_agent_gets_empty(self):
        assert patent_skill_directive("普通小A") == ""
        assert patent_skill_directive(None) == ""

    def test_apply_is_idempotent_and_preserves_prompt(self):
        prompt = "你是专利权利要求智能体。"
        out = apply_patent_skill_directive(prompt, "专利权利要求智能体")
        assert "## 你的专属技能（专利写作）" in out
        # 二次调用不重复追加
        again = apply_patent_skill_directive(out, "专利权利要求智能体")
        assert again == out

    def test_apply_skips_empty_prompt(self):
        assert apply_patent_skill_directive(None, "专利权利要求智能体") is None
        assert apply_patent_skill_directive("", "专利权利要求智能体") == ""


class TestDomainConditionalSkills:
    def test_domain_skills_are_marked(self):
        assert _read_registered_skill("patent-mechanical-drafting").domain == "mechanical"
        assert _read_registered_skill("patent-chemistry-drafting").domain == "chemistry"
        # 基础能力不带 domain 标记
        assert _read_registered_skill("patent-application").domain is None
        assert _read_registered_skill("patent-triz").domain is None

    def test_directive_groups_base_and_domain(self):
        text = patent_skill_directive("专利权利要求智能体")
        assert "基础能力" in text
        assert "领域能力（条件触发）" in text
        # 领域能力条目应出现在领域分组中
        domain_idx = text.index("领域能力")
        assert text.index("机械结构撰写") > domain_idx
        assert text.index("化学组合物撰写") > domain_idx
