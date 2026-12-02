"""Patent-agent installation contract."""

from scripts.install_patent_agents import PATENT_AGENT_NAMES, _templates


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
