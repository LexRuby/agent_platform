import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image

from app.patent_figure_tools import (
    RenderPatentFigures,
    patent_figure_tools_for_agent,
)
from app.patent_figures import _font, build_patent_document, render_figure_package
from app.prompt_templates import list_prompt_templates


def _payload():
    return {
        "case_name": "教育游戏",
        "figures": [
            {
                "number": 1,
                "title": "方法流程",
                "kind": "方法流程图",
                "steps": ["生成虚拟环境", "配置教育游戏", "输出学习评估"],
                "embodiments": ["实施例一"],
            },
            {
                "number": 2,
                "title": "系统架构",
                "kind": "系统架构图",
                "steps": ["输入层", "FOPNet功效分析模块", "输出层"],
                "embodiments": ["实施例四", "实施例五"],
                "abstract": True,
            },
        ],
    }


def test_font_prefers_chinese_font_with_latin_digits():
    if Path("/usr/share/fonts/simhei/SimHei.ttf").is_file():
        assert _font(36).path == "/usr/share/fonts/simhei/SimHei.ttf"


def test_render_package_creates_editable_figures_and_manifest(tmp_path):
    result = render_figure_package(tmp_path, _payload())
    assert result["ok"] is True
    assert result["abstract_figure"] == 2
    assert result["validation"]["passed"] is True
    for figure in result["figures"]:
        for key in ("png", "svg", "mmd"):
            assert (tmp_path / figure[key]).is_file()
        with Image.open(tmp_path / figure["png"]) as image:
            assert image.width == 1600
            assert image.info["dpi"][0] > 299
        assert "flowchart TD" in (tmp_path / figure["mmd"]).read_text(encoding="utf-8")
        assert "<svg" in (tmp_path / figure["svg"]).read_text(encoding="utf-8")
    manifest = json.loads((tmp_path / result["manifest"]).read_text(encoding="utf-8"))
    assert manifest["figures"][1]["embodiments"] == ["实施例四", "实施例五"]
    description = (tmp_path / result["figure_description"]).read_text(encoding="utf-8")
    assert "摘要附图：图2 系统架构" in description


def test_build_docx_embeds_real_images_and_editable_sources(tmp_path):
    Document = pytest.importorskip("docx").Document
    rendered = render_figure_package(tmp_path, _payload())
    source = tmp_path / "具体实施方式.md"
    source.write_text("# 具体实施方式\n\n## 实施例一\n\n| 步骤 | 内容 |\n|---|---|\n| S1 | 生成环境 |\n", encoding="utf-8")
    result = build_patent_document(tmp_path, {
        "source_path": source.name,
        "manifest_path": rendered["manifest"],
    })
    docx_path = tmp_path / result["docx"]
    assert docx_path.is_file()
    with ZipFile(docx_path) as archive:
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
        assert len(media) == 2
    paragraphs = [p.text for p in Document(docx_path).paragraphs]
    assert "图1 方法流程" in paragraphs
    assert any("可编辑源文件" in text and ".mmd" in text for text in paragraphs)


def test_docx_inserts_figures_next_to_matching_embodiments(tmp_path):
    Document = pytest.importorskip("docx").Document
    payload = _payload()
    payload["figures"][0]["embodiments"] = ["实施例一"]
    payload["figures"][1]["embodiments"] = ["实施例二"]
    rendered = render_figure_package(tmp_path, payload)
    source = tmp_path / "具体实施方式.md"
    source.write_text(
        "# 具体实施方式\n\n## 实施例一\n\n内容A\n\n## 实施例二\n\n内容B\n",
        encoding="utf-8",
    )
    result = build_patent_document(tmp_path, {
        "source_path": source.name,
        "manifest_path": rendered["manifest"],
    })
    paragraphs = [p.text for p in Document(tmp_path / result["docx"]).paragraphs]
    assert paragraphs.index("内容A") < paragraphs.index("图1 方法流程") < paragraphs.index("内容B")
    assert paragraphs.index("内容B") < paragraphs.index("图2 系统架构")


def test_render_rejects_invalid_numbering_and_missing_embodiments(tmp_path):
    payload = _payload()
    payload["figures"][0]["number"] = 2
    with pytest.raises(ValueError, match="连续编号"):
        render_figure_package(tmp_path, payload)
    payload = _payload()
    payload["figures"][0]["embodiments"] = []
    with pytest.raises(ValueError, match="embodiments"):
        render_figure_package(tmp_path, payload)


def test_docx_paths_cannot_escape_workspace(tmp_path):
    with pytest.raises(ValueError, match="相对路径"):
        build_patent_document(tmp_path, {
            "source_path": "../secret.md",
            "manifest_path": "outputs/demo/figure_manifest.json",
        })


@pytest.mark.asyncio
async def test_tool_result_contains_text_paths_not_image_blocks(tmp_path):
    chunk = await RenderPatentFigures(tmp_path).call(**_payload())
    assert len(chunk.content) == 1
    assert chunk.content[0].type == "text"
    result = json.loads(chunk.content[0].text)
    assert result["ok"] is True
    assert "base64" not in chunk.content[0].text


@pytest.mark.asyncio
async def test_figure_tools_are_scoped_and_bound_to_current_workspace(tmp_path):
    class Storage:
        def __init__(self, prompt):
            self.prompt = prompt

        async def get_agent(self, user_id, agent_id):
            return SimpleNamespace(data=SimpleNamespace(system_prompt=self.prompt))

        async def get_session(self, user_id, agent_id, session_id):
            return SimpleNamespace(config=SimpleNamespace(workspace_id="bound-workspace"))

    class Workspaces:
        def __init__(self):
            self.workspace_id = None

        async def get_workspace(self, user_id, agent_id, session_id, workspace_id=None):
            self.workspace_id = workspace_id
            return SimpleNamespace(workdir=str(tmp_path))

    workspaces = Workspaces()
    tools = await patent_figure_tools_for_agent(
        Storage("你是「专利公式图表智能体」"), workspaces, "u", "a", "s",
    )
    assert [tool.name for tool in tools] == ["render_patent_figures", "build_patent_docx"]
    assert workspaces.workspace_id == "bound-workspace"
    assert await patent_figure_tools_for_agent(
        Storage("普通助手"), Workspaces(), "u", "a", "s",
    ) == []


def test_patent_prompts_require_real_figure_tools():
    templates = {item["name"]: item["content"] for item in list_prompt_templates()}
    for name in ("专利公式图表智能体", "专利具体实施方式智能体", "专利说明书摘要智能体"):
        assert "render_patent_figures" in templates[name]
    assert "无法出图" in templates["专利公式图表智能体"]
    assert "没有图片文件" in templates["专利说明书摘要智能体"]
    assert "build_patent_docx" in templates["专利公式图表智能体"]
    assert "禁止逐图或分批调用" in templates["专利公式图表智能体"]
