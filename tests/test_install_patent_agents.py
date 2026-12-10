"""Patent-agent installation contract."""

from app.agent_type import LEADER, MEMBER
from scripts.install_patent_agents import PATENT_AGENT_NAMES, _agent_type, _max_iters, _templates


def test_patent_agents_are_installable():
    templates = _templates()
    assert tuple(templates) == PATENT_AGENT_NAMES
    assert "agentforge-profile: patent-drafting" in templates["专利说明书摘要智能体"]
    assert "agentforge-profile: patent-drafting" in templates["专利权利要求智能体"]
    assert "agentforge-profile: patent-drafting" in templates["专利背景技术智能体"]
    assert "agentforge-profile: patent-drafting" in templates["专利发明内容智能体"]
    assert "agentforge-profile: patent-drafting" in templates["专利具体实施方式智能体"]
    assert "agentforge-profile: patent-technology-extraction" in templates["专利技术信息提取智能体"]
    assert "agentforge-profile: patent-technology-analysis" in templates["专利技术方案分析智能体"]
    # 新增 8 个小A统一走 patent-drafting 写作侧装配（检索 + 质量工具）
    for name in (
        "专利划界检索智能体",
        "专利差异化独权骨架智能体",
        "专利上位概括智能体",
        "专利方案融合评估智能体",
        "专利方案润色智能体",
        "专利参考文献校对智能体",
        "专利公式图表智能体",
        "专利AI去除智能体",
    ):
        assert "agentforge-profile: patent-drafting" in templates[name], name


def test_patent_leader_is_not_classified_as_small_agent():
    assert _agent_type("专利撰写主理人") == LEADER
    assert all(_agent_type(name) == MEMBER for name in PATENT_AGENT_NAMES if name != "专利撰写主理人")


def test_background_prompt_has_bounded_single_pass_research():
    content = _templates()["专利背景技术智能体"]
    assert "search_patents` 全过程最多一次" in content
    assert "get_patent_details` 最多一次" in content
    assert "check_patent_terminology` 最多一次" in content
    assert "只用 Write 完整写入一次" in content
    assert _max_iters("专利背景技术智能体") == 20


def test_reference_prompt_has_single_write_bounded_delivery():
    content = _templates()["专利参考文献校对智能体"]
    assert "只用 Write 完整写入一次" in content
    assert "不调用 Edit/MultiEdit" in content
    assert "8000 字以内" in content


def test_polish_prompt_has_single_write_bounded_delivery():
    content = _templates()["专利方案润色智能体"]
    assert "只用 Write 完整写入一次" in content
    assert "不调用 Edit/MultiEdit" in content
    assert "8000 字以内" in content
    assert "不留到下一轮" in content


def test_fusion_prompt_isolated_inputs_and_single_write():
    content = _templates()["专利方案融合评估智能体"]
    assert "不遍历或读取工作区其他历史产物" in content
    assert "只用 Write 完整写入一次" in content
    assert "8000 字以内" in content


def test_invention_prompt_uses_full_text_once_for_quality_checks():
    content = _templates()["专利发明内容智能体"]
    assert "各最多一次" in content
    assert "传入完整章节正文" in content
    assert "只用 Write 完整写入一次" in content


def test_abstract_prompt_has_single_write_delivery():
    content = _templates()["专利说明书摘要智能体"]
    assert "只用 Write 完整写入一次" in content
    assert "不调用 Edit/MultiEdit" in content
    assert "工作区相对 PNG 路径" in content


def test_search_prompt_has_bounded_report_delivery():
    content = _templates()["专利划界检索智能体"]
    assert "报告控制在 4000 字以内" in content
    assert "只用 Write 完整写入一次" in content
    assert "不用 Bash 做行数或结尾检查" in content


def test_skeleton_prompt_has_bounded_grouped_delivery():
    content = _templates()["专利差异化独权骨架智能体"]
    assert "最多 8 组" in content
    assert "不超过 3000 字" in content
    assert "只用 Write 完整写入一次" in content
    assert _max_iters("专利差异化独权骨架智能体") == 12


def test_iteration_limits_are_scoped_to_known_looping_agents():
    assert _max_iters("专利上位概括智能体") == 20
    assert _max_iters("专利公式图表智能体") == 20
    assert _max_iters("专利具体实施方式智能体") == 20
    assert _max_iters("专利AI去除智能体") == 20


def test_claims_prompt_avoids_task_management_for_one_case():
    content = _templates()["专利权利要求智能体"]
    assert "不主动组建团队" in content
    assert "不调用 TaskCreate/TaskUpdate" in content
    assert "避免重复 Glob/Read" in content
    assert "通过 TeamSay 汇报" in content


def test_embodiment_prompt_has_bounded_write_then_verify_workflow():
    content = _templates()["专利具体实施方式智能体"]
    assert "先一次性写完整正文" in content
    assert "`search_patents` 最多一次" in content
    assert "各最多一次" in content
    assert "不在正文写作阶段调用附图工具" in content
    assert "不得因此追加 Grep" in content
    assert "不得再用 Read 确认最终文件状态" in content
    assert "只用 Write 完整写入一次" in content
    assert "不用 Grep/Bash 重复抽查" in content
    assert "不得留到下一轮" in content


def test_ai_removal_prompt_has_single_pass_delivery_budget():
    content = _templates()["专利AI去除智能体"]
    assert "最多读取一次" in content
    assert "最多写入一次" in content
    assert "不进行多轮全篇重写" in content


def test_generalization_prompt_has_bounded_single_agent_workflow():
    content = _templates()["专利上位概括智能体"]
    assert "TeamCreate/AgentCreate" in content
    assert "最多调用一次 `search_patents`" in content
    assert "回复一次" in content
    assert "不重复读取、重复校验" in content
