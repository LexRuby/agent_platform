import json
import xml.etree.ElementTree as ET

import pytest
from PIL import Image, ImageDraw

from app.patent_figure_scene import _font, _node_lines, _scene, _wrapped_lines, render_scene
from app.patent_figures import render_figure_package


def _complex_figure():
    return {
        "number": 1,
        "title": "分支与回退",
        "kind": "分层流程图",
        "steps": ["构建环境", "功效分析", "评估反馈"],
        "nodes": [
            {"id": "input", "label": "构建虚拟环境", "row": 1, "column": 1, "color": "blue"},
            {"id": "record", "label": "场景记录", "row": 1, "column": 2, "color": "gray"},
            {"id": "analysis", "label": "功效分析", "row": 2, "column": 1, "color": "orange"},
            {"id": "output", "label": "学习评估", "row": 3, "column": 1, "color": "green"},
            {"id": "optional", "label": "可选反馈调整", "row": 4, "column": 1, "dashed": True},
        ],
        "edges": [
            {"source": "input", "target": "record", "label": "场景标识", "route": "direct"},
            {"source": "input", "target": "analysis", "label": "环境配置"},
            {"source": "analysis", "target": "output", "label": "变化结果"},
            {"source": "output", "target": "optional", "label": "评估记录"},
            {"source": "optional", "target": "input", "label": "可选回退", "dashed": True, "route": "left"},
        ],
        "embodiments": ["实施例一"],
    }


def test_complex_scene_renders_branches_side_records_and_feedback(tmp_path):
    figure = _complex_figure()
    png = tmp_path / "figure.png"
    svg = tmp_path / "figure.svg"
    mmd = tmp_path / "figure.mmd"

    render_scene(figure, png, svg, mmd)

    with Image.open(png) as image:
        assert image.width >= 1200
        assert image.info["dpi"][0] > 299
    svg_text = svg.read_text(encoding="utf-8")
    ET.fromstring(svg_text)
    assert "polyline" in svg_text
    assert "stroke-dasharray" in svg_text
    assert "#e8f4fb" in svg_text and "#edf7ed" in svg_text
    mermaid = mmd.read_text(encoding="utf-8")
    assert "flowchart TD" in mermaid
    assert "-.->" in mermaid
    assert "可选回退" in mermaid
    assert "场景记录" in mermaid


def test_nodes_and_edges_can_replace_steps_in_tool_payload(tmp_path):
    result = render_figure_package(tmp_path, {
        "case_name": "复杂附图",
        "figures": [_complex_figure()],
    })
    assert result["ok"] is True
    manifest = json.loads((tmp_path / result["manifest"]).read_text(encoding="utf-8"))
    assert manifest["figures"][0]["nodes"][0]["id"] == "input"
    assert (tmp_path / result["figures"][0]["png"]).is_file()


def test_invalid_edge_reference_is_rejected(tmp_path):
    figure = _complex_figure()
    figure["edges"][0]["target"] = "missing"
    with pytest.raises(ValueError, match="已定义节点"):
        render_scene(figure, tmp_path / "unused.png", tmp_path / "unused.svg", tmp_path / "unused.mmd")


def test_duplicate_node_id_is_rejected(tmp_path):
    figure = _complex_figure()
    figure["nodes"][1]["id"] = "input"
    with pytest.raises(ValueError, match="重复"):
        render_scene(figure, tmp_path / "unused.png", tmp_path / "unused.svg", tmp_path / "unused.mmd")


def test_wrapping_preserves_ascii_words_and_module_numbers():
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    lines = _wrapped_lines(draw, "任务链管理模块 806 FOPNet", _font(32), 180)
    assert any("806" in line for line in lines)
    assert any("FOPNet" in line for line in lines)
    assert "80" not in lines
    assert "6" not in lines
    assert "FOP" not in lines


def test_long_labels_expand_row_height_instead_of_overflowing():
    figure = _complex_figure()
    figure["nodes"][0]["label"] = "长文本模块说明" * 30
    scene = _scene(figure)
    node = scene["nodes"]["input"]
    assert node["h"] >= len(_node_lines(node)) * 42 + 36
    assert scene["height"] > 1210
