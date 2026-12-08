import json
import xml.etree.ElementTree as ET

import pytest
from PIL import Image, ImageDraw

from app.patent_figure_scene import (
    _GRAYSCALE_COLORS,
    _edge_label_layout,
    _font,
    _node_lines,
    _overlap_area,
    _points,
    _scene,
    _wrapped_lines,
    render_scene,
)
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


def test_patent_grayscale_mode_is_pure_black_and_white():
    assert set(_GRAYSCALE_COLORS.values()) == {"#ffffff"}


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


def test_edge_labels_stay_inside_canvas_and_do_not_cover_nodes():
    scene = _scene(_complex_figure())
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    layouts = []
    for edge in scene["edges"]:
        if not edge.get("label"):
            continue
        layout = _edge_label_layout(scene, _points(scene, edge), edge["label"], draw, layouts)
        layouts.append(layout)
        left, top, right, bottom = layout["rect"]
        assert left >= 0 and top >= 0
        assert right <= scene["width"] and bottom <= scene["height"]
        for node in scene["nodes"].values():
            node_rect = (node["x"], node["y"], node["x"] + node["w"], node["y"] + node["h"])
            assert _overlap_area(layout["rect"], node_rect) == 0


def test_self_loop_leaves_node_text_unobstructed(tmp_path):
    figure = _complex_figure()
    figure["edges"] = [{
        "source": "input",
        "target": "input",
        "label": "功能-功能关系（促进/抑制/依赖）",
        "dashed": True,
    }]
    scene = _scene(figure)
    points = _points(scene, figure["edges"][0])
    assert min(point[1] for point in points) >= scene["nodes"]["input"]["y"]
    render_scene(figure, tmp_path / "self.png", tmp_path / "self.svg", tmp_path / "self.mmd")
    assert "功能-功能关系" in (tmp_path / "self.svg").read_text(encoding="utf-8")


def test_long_ascii_token_and_title_are_wrapped_to_canvas():
    figure = _complex_figure()
    figure["title"] = "超长附图标题" * 30
    figure["nodes"][0]["label"] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 20
    scene = _scene(figure)
    assert len(scene["title_lines"]) > 1
    assert len(_node_lines(scene["nodes"]["input"])) > 1
    assert scene["nodes"]["input"]["h"] >= len(_node_lines(scene["nodes"]["input"])) * 42 + 36
