import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image, ImageChops

from app.patent_figure_tools import (
    RenderPatentFigures,
    patent_figure_tools_for_agent,
)
from app.patent_figures import (
    _font,
    build_patent_document,
    refine_figure_package,
    render_figure_package,
)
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
    assert manifest["color_mode"] == "grayscale"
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
    manifest = json.loads((tmp_path / rendered["manifest"]).read_text(encoding="utf-8"))
    assert manifest["document"] == {"source_path": source.name, "output_path": result["docx"]}


def test_grayscale_mode_updates_real_png_svg_and_preserves_document_metadata(tmp_path):
    payload = _payload()
    payload["figures"] = payload["figures"][:1]
    rendered = render_figure_package(tmp_path, payload)
    source = tmp_path / "具体实施方式.md"
    source.write_text("# 具体实施方式\n\n## 实施例一\n\n内容\n", encoding="utf-8")
    document = build_patent_document(tmp_path, {
        "source_path": source.name,
        "manifest_path": rendered["manifest"],
    })
    grayscale = render_figure_package(tmp_path, {**payload, "color_mode": "grayscale"})
    assert grayscale["color_mode"] == "grayscale"
    with Image.open(tmp_path / grayscale["figures"][0]["png"]) as image:
        red, green, blue = image.convert("RGB").split()
        assert ImageChops.difference(red, green).getbbox() is None
        assert ImageChops.difference(red, blue).getbbox() is None
    svg = (tmp_path / grayscale["figures"][0]["svg"]).read_text(encoding="utf-8")
    assert "#e8f4fb" not in svg
    rects = [element for element in ET.fromstring(svg).iter() if element.tag.endswith("rect")]
    assert rects and all(element.get("fill") in {"white", "#ffffff"} for element in rects)
    manifest = json.loads((tmp_path / grayscale["manifest"]).read_text(encoding="utf-8"))
    assert manifest["color_mode"] == "grayscale"
    assert manifest["document"]["output_path"] == document["docx"]


def test_refine_figures_accumulates_changes_in_final_docx(tmp_path):
    pytest.importorskip("docx")
    rendered = render_figure_package(tmp_path, _payload())
    source = tmp_path / "具体实施方式.md"
    source.write_text("## 实施例一\n\n内容A\n", encoding="utf-8")
    built = build_patent_document(tmp_path, {
        "source_path": source.name,
        "manifest_path": rendered["manifest"],
    })
    figure1_before = (tmp_path / rendered["figures"][0]["png"]).read_bytes()
    figure2_before = (tmp_path / rendered["figures"][1]["png"]).read_bytes()

    refined1 = refine_figure_package(tmp_path, {
        "manifest_path": rendered["manifest"],
        "figure_number": 1,
        "figure": {"steps": ["优化输入", "优化处理", "优化输出"]},
    })
    assert refined1["docx"] == built["docx"]
    assert (tmp_path / rendered["figures"][1]["png"]).read_bytes() == figure2_before
    figure1_after = (tmp_path / refined1["figure"]["png"]).read_bytes()
    assert figure1_after != figure1_before

    refined2 = refine_figure_package(tmp_path, {
        "manifest_path": rendered["manifest"],
        "figure_number": 2,
        "figure": {"steps": ["第二层输入", "FOPNet优化模块", "第二层输出"]},
    })
    assert (tmp_path / refined1["figure"]["png"]).read_bytes() == figure1_after
    manifest = json.loads((tmp_path / rendered["manifest"]).read_text(encoding="utf-8"))
    assert manifest["figures"][0]["steps"] == ["优化输入", "优化处理", "优化输出"]
    assert manifest["figures"][1]["steps"] == ["第二层输入", "FOPNet优化模块", "第二层输出"]
    assert manifest["color_mode"] == "grayscale"
    expected_hashes = {
        hashlib.sha256((tmp_path / figure["png"]).read_bytes()).hexdigest()
        for figure in manifest["figures"]
    }
    with ZipFile(tmp_path / built["docx"]) as archive:
        media_hashes = {
            hashlib.sha256(archive.read(name)).hexdigest()
            for name in archive.namelist() if name.startswith("word/media/")
        }
    assert media_hashes == expected_hashes


def test_refine_complex_nodes_updates_steps_without_touching_other_figures(tmp_path):
    rendered = render_figure_package(tmp_path, _payload())
    other_before = (tmp_path / rendered["figures"][1]["png"]).read_bytes()
    result = refine_figure_package(tmp_path, {
        "manifest_path": rendered["manifest"],
        "figure_number": 1,
        "figure": {
            "nodes": [
                {"id": "input", "label": "复杂输入", "row": 1, "column": 1},
                {"id": "output", "label": "复杂输出", "row": 2, "column": 1},
            ],
            "edges": [{"source": "input", "target": "output", "label": "处理"}],
        },
    })
    assert result["figure"]["steps"] == ["复杂输入", "复杂输出"]
    assert result["figure"]["nodes"][1]["id"] == "output"
    assert (tmp_path / rendered["figures"][1]["png"]).read_bytes() == other_before


def test_refine_rejects_invalid_requests_without_side_effects(tmp_path):
    rendered = render_figure_package(tmp_path, _payload())
    manifest_path = tmp_path / rendered["manifest"]
    before = manifest_path.read_bytes()
    with pytest.raises(ValueError, match="不存在图99"):
        refine_figure_package(tmp_path, {
            "manifest_path": rendered["manifest"],
            "figure_number": 99,
            "figure": {"steps": ["无效"]},
        })
    with pytest.raises(ValueError, match="figure 必须"):
        refine_figure_package(tmp_path, {
            "manifest_path": rendered["manifest"],
            "figure_number": 1,
            "figure": None,
        })
    with pytest.raises(ValueError, match="相对路径"):
        refine_figure_package(tmp_path, {
            "manifest_path": "../figure_manifest.json",
            "figure_number": 1,
            "figure": {"steps": ["无效"]},
        })
    with pytest.raises(ValueError, match="color_mode"):
        render_figure_package(tmp_path, {**_payload(), "color_mode": "sepia"})
    assert manifest_path.read_bytes() == before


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
    assert [tool.name for tool in tools] == [
        "render_patent_figures",
        "refine_patent_figure",
        "build_patent_docx",
    ]
    assert workspaces.workspace_id == "bound-workspace"
    claim_tools = await patent_figure_tools_for_agent(
        Storage("你是「专利权利要求智能体」"), Workspaces(), "u", "a", "s",
    )
    assert "render_patent_figures" in [tool.name for tool in claim_tools]
    assert await patent_figure_tools_for_agent(
        Storage("普通助手"), Workspaces(), "u", "a", "s",
    ) == []


def test_patent_prompts_require_real_figure_tools():
    templates = {item["name"]: item["content"] for item in list_prompt_templates()}
    for name in ("专利公式图表智能体", "专利具体实施方式智能体", "专利说明书摘要智能体", "专利权利要求智能体"):
        assert "render_patent_figures" in templates[name]
    assert "摘要附图建议（未生成图片）" in templates["专利权利要求智能体"]
    assert "不得只写“图1”而缺少图片文件" in templates["专利权利要求智能体"]
    assert "无法出图" in templates["专利公式图表智能体"]
    assert "没有图片文件" in templates["专利说明书摘要智能体"]
    assert "build_patent_docx" in templates["专利公式图表智能体"]
    assert "refine_patent_figure" in templates["专利公式图表智能体"]
    assert "必须逐幅给出真实 PNG 相对路径" in templates["专利公式图表智能体"]
    assert "节点内部只能白色填充" in templates["专利公式图表智能体"]
    assert "禁止逐图或分批调用" in templates["专利公式图表智能体"]
