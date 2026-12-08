"""Shared node/edge scene renderer for patent PNG, SVG and Mermaid artifacts."""

from __future__ import annotations

import html
import math
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

_FONTS = (
    "/usr/share/fonts/simhei/SimHei.ttf",
    "/usr/share/fonts/google-droid-fonts/DroidSansFallback.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in _FONTS:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default(size=size)


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bounds = draw.textbbox((0, 0), text, font=font)
    return bounds[2] - bounds[0]


def _wrapped_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines = []
    for paragraph in text.split("\n"):
        current = ""
        for token in re.findall(r"[A-Za-z0-9_./:+\-]+|\s+|.", paragraph):
            if _text_width(draw, token, font) > width:
                if current:
                    lines.append(current.rstrip())
                    current = ""
                chunk = ""
                for char in token:
                    if chunk and _text_width(draw, chunk + char, font) > width:
                        lines.append(chunk)
                        chunk = char
                    else:
                        chunk += char
                current = chunk
                continue
            candidate = current + token
            if current and _text_width(draw, candidate, font) > width:
                lines.append(current.rstrip())
                current = token.lstrip()
            else:
                current = candidate
        if current:
            lines.append(current.rstrip())
    return lines or [""]


_COLORS = {
    "white": "#ffffff",
    "blue": "#e8f4fb",
    "green": "#edf7ed",
    "orange": "#fff3e5",
    "purple": "#f1eafb",
    "gray": "#f3f4f6",
}

_GRAYSCALE_COLORS = {
    "white": "#ffffff",
    "blue": "#ffffff",
    "green": "#ffffff",
    "orange": "#ffffff",
    "purple": "#ffffff",
    "gray": "#ffffff",
}

COLOR_MODES = {"color", "grayscale"}


def _scene(figure: dict[str, Any]) -> dict[str, Any]:
    nodes = figure.get("nodes") or [
        {
            "id": f"n{index}",
            "label": label,
            "row": index,
            "column": 1,
        }
        for index, label in enumerate(figure["steps"], 1)
    ]
    edges = figure.get("edges")
    if edges is None:
        node_ids = [str(node["id"]) for node in nodes]
        edges = [
            {"source": source, "target": target}
            for source, target in zip(node_ids[:-1], node_ids[1:])
        ]
    if not nodes:
        raise ValueError("附图至少需要一个节点")
    by_id = {}
    for node in nodes:
        node_id = str(node.get("id") or "").strip()
        label = str(node.get("label") or "").strip()
        if not node_id or not label:
            raise ValueError("每个节点都需要非空 id 和 label")
        if node_id in by_id:
            raise ValueError(f"节点 id 重复: {node_id}")
        by_id[node_id] = node
    for edge in edges:
        if edge.get("source") not in by_id or edge.get("target") not in by_id:
            raise ValueError("连线 source/target 必须引用已定义节点")

    columns = max(int(node.get("column", 1)) for node in nodes)
    rows = max(int(node.get("row", 1)) for node in nodes)
    width = max(1600, 180 * columns + 360)
    column_width = (width - 120) / columns
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    title = f"图{figure['number']} {figure['title']}"
    title_lines = _wrapped_lines(probe, title, _font(44), width - 120)
    row_heights = {}
    row_offsets = {}
    next_y = 140 + (len(title_lines) - 1) * 54
    # 行间距同时容纳箭头和连线标签，避免标签白底盖住相邻节点文字。
    row_gap = 84
    for row in range(1, rows + 1):
        row_nodes = [node for node in nodes if int(node.get("row", 1)) == row]
        max_lines = 1
        for node in row_nodes:
            column_span = max(1, int(node.get("col_span", node.get("column_span", 1))))
            node_width = column_width * column_span - 36
            lines = _wrapped_lines(
                probe, node["label"], _font(32), max(100, node_width - 56),
            )
            max_lines = max(max_lines, len(lines))
        row_heights[row] = max(204 + row_gap, max_lines * 42 + 36 + row_gap)
        row_offsets[row] = next_y
        next_y += row_heights[row]
    height = next_y + 80
    positioned = {}
    for node in nodes:
        row = int(node.get("row", 1))
        column = int(node.get("column", 1))
        row_span = max(1, int(node.get("row_span", 1)))
        column_span = max(1, int(node.get("col_span", node.get("column_span", 1))))
        if row < 1 or column < 1 or row + row_span - 1 > rows or column + column_span - 1 > columns:
            raise ValueError(f"节点 {node['id']} 的行列位置超出画布")
        x = 60 + (column - 1) * column_width + 18
        y = row_offsets[row] + row_gap / 2
        w = column_width * column_span - 36
        h = sum(row_heights[index] for index in range(row, row + row_span)) - row_gap
        positioned[node["id"]] = {
            **node,
            "x": x,
            "y": y,
            "w": w,
            "h": h,
            "cx": x + w / 2,
            "cy": y + h / 2,
        }
    return {
        "width": width,
        "height": height,
        "title": title,
        "title_lines": title_lines,
        "nodes": positioned,
        "edges": edges,
    }


def _boundary(node: dict[str, Any], side: str) -> tuple[float, float]:
    return {
        "top": (node["cx"], node["y"]),
        "bottom": (node["cx"], node["y"] + node["h"]),
        "left": (node["x"], node["cy"]),
        "right": (node["x"] + node["w"], node["cy"]),
    }[side]


def _points(scene: dict[str, Any], edge: dict[str, Any]) -> list[tuple[float, float]]:
    source = scene["nodes"][edge["source"]]
    target = scene["nodes"][edge["target"]]
    if source is target:
        use_right = source["x"] + source["w"] + 120 < scene["width"]
        side = "right" if use_right else "left"
        direction = 1 if use_right else -1
        start = (source["cx"] + direction * source["w"] / 2, source["cy"] - 42)
        end = (source["cx"] + direction * source["w"] / 2, source["cy"] + 42)
        outside = start[0] + direction * 84
        return [start, (outside, start[1]), (outside, end[1]), end]
    route = edge.get("route") or "orth"
    if (
        not edge.get("route")
        and int(target.get("row", 1)) > int(source.get("row", 1)) + 1
        and abs(target["cx"] - source["cx"]) < 1
    ):
        start = _boundary(source, "right")
        end = _boundary(target, "right")
        outside = min(scene["width"] - 20, max(start[0], end[0]) + 48)
        return [start, (outside, start[1]), (outside, end[1]), end]
    if route in ("left", "right") and (
        target["cy"] < source["cy"] - 20 or edge.get("back")
    ):
        side = "left" if route == "left" else "right"
        start = _boundary(source, side)
        end = _boundary(target, side)
        outside = 20 if route == "left" else scene["width"] - 20
        return [start, (outside, start[1]), (outside, end[1]), end]
    if route in ("left", "right"):
        route = "direct"
    if route == "direct":
        dx = target["cx"] - source["cx"]
        dy = target["cy"] - source["cy"]
        if abs(dx) >= abs(dy):
            start_side = "right" if dx >= 0 else "left"
            end_side = "left" if dx >= 0 else "right"
        else:
            start_side = "bottom" if dy >= 0 else "top"
            end_side = "top" if dy >= 0 else "bottom"
        return [_boundary(source, start_side), _boundary(target, end_side)]
    if target["cy"] > source["cy"] + 20:
        start = _boundary(source, "bottom")
        end = _boundary(target, "top")
        mid_y = (start[1] + end[1]) / 2
        return [start, (start[0], mid_y), (end[0], mid_y), end]
    if target["cy"] < source["cy"] - 20:
        start = _boundary(source, "top")
        end = _boundary(target, "bottom")
        mid_y = (start[1] + end[1]) / 2
        return [start, (start[0], mid_y), (end[0], mid_y), end]
    if target["cx"] >= source["cx"]:
        start = _boundary(source, "right")
        end = _boundary(target, "left")
    else:
        start = _boundary(source, "left")
        end = _boundary(target, "right")
    mid_x = (start[0] + end[0]) / 2
    return [start, (mid_x, start[1]), (mid_x, end[1]), end]


def _arrow_end(points: list[tuple[float, float]]) -> tuple[tuple[float, float], tuple[float, float]]:
    end = points[-1]
    for start, finish in zip(reversed(points[:-1]), reversed(points[1:-1] + [end])):
        if start != finish:
            return start, end
    return points[-2], end


def _arrow(draw: ImageDraw.ImageDraw, points: list[tuple[float, float]], dashed: bool) -> None:
    previous, end = _arrow_end(points)
    for start, finish in zip(points[:-1], points[1:]):
        if not dashed:
            draw.line((*start, *finish), fill="black", width=3)
            continue
        distance = math.dist(start, finish)
        if distance == 0:
            continue
        for offset in range(0, int(distance), 18):
            ratio_start = offset / distance
            ratio_end = min(offset + 10, distance) / distance
            a = (start[0] + (finish[0] - start[0]) * ratio_start,
                 start[1] + (finish[1] - start[1]) * ratio_start)
            b = (start[0] + (finish[0] - start[0]) * ratio_end,
                 start[1] + (finish[1] - start[1]) * ratio_end)
            draw.line((*a, *b), fill="black", width=3)
    angle = math.atan2(end[1] - previous[1], end[0] - previous[0])
    size = 15
    left = (
        end[0] - size * math.cos(angle) + size * 0.6 * math.sin(angle),
        end[1] - size * math.sin(angle) - size * 0.6 * math.cos(angle),
    )
    right = (
        end[0] - size * math.cos(angle) - size * 0.6 * math.sin(angle),
        end[1] - size * math.sin(angle) + size * 0.6 * math.cos(angle),
    )
    draw.polygon([end, left, right], fill="black")


def _node_lines(node: dict[str, Any]) -> list[str]:
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    return _wrapped_lines(probe, node["label"], _font(32), max(100, node["w"] - 56))


def _svg_points(points: list[tuple[float, float]]) -> str:
    return " ".join(f"{x:g},{y:g}" for x, y in points)


def _overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return width * height


def _edge_label_layout(
    scene: dict[str, Any],
    points: list[tuple[float, float]],
    label: str,
    draw: ImageDraw.ImageDraw,
    previous: list[dict[str, Any]],
) -> dict[str, Any]:
    font = _font(25)
    lines = _wrapped_lines(draw, label, font, 320)
    line_widths = [_text_width(draw, line, font) for line in lines]
    width = max(line_widths) + 16
    height = len(lines) * 32 + 10
    node_rects = [
        (node["x"] - 8, node["y"] - 8, node["x"] + node["w"] + 8, node["y"] + node["h"] + 8)
        for node in scene["nodes"].values()
    ]
    label_rects = [item["rect"] for item in previous]
    # 候选位置优先贴近原连线；与节点、既有标签碰撞或出界时提高代价。
    candidates = []
    for segment_index, (start, finish) in enumerate(zip(points[:-1], points[1:])):
        distance = math.dist(start, finish)
        if distance == 0:
            continue
        normal_x = -(finish[1] - start[1]) / distance
        normal_y = (finish[0] - start[0]) / distance
        for fraction in (0.5, 0.35, 0.65):
            base_x = start[0] + (finish[0] - start[0]) * fraction
            base_y = start[1] + (finish[1] - start[1]) * fraction
            for offset in (0, 56, -56, 132, -132, 220, -220):
                x = base_x + normal_x * offset
                y = base_y + normal_y * offset
                rect = (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
                score = segment_index * 2 + abs(fraction - 0.5) * 10 + abs(offset) / 50
                if rect[0] < 12 or rect[1] < 110 or rect[2] > scene["width"] - 12 or rect[3] > scene["height"] - 12:
                    score += 1_000_000
                for other in [*node_rects, *label_rects]:
                    overlap = _overlap_area(rect, other)
                    if overlap:
                        score += 100_000 + overlap * 100
                candidates.append((score, x, y, rect))
    if not candidates:
        raise ValueError(f"连线标签无法布局: {label}")
    _, x, y, rect = min(candidates, key=lambda item: item[0])
    return {
        "label": label,
        "lines": lines,
        "line_widths": line_widths,
        "x": x,
        "y": y,
        "rect": rect,
        "font": font,
    }


def render_scene(
    figure: dict[str, Any],
    png_path: Path,
    svg_path: Path,
    mmd_path: Path,
    color_mode: str = "color",
) -> None:
    if color_mode not in COLOR_MODES:
        raise ValueError("color_mode 必须是 color 或 grayscale")
    scene = _scene(figure)
    width = scene["width"]
    height = scene["height"]
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(44)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="black"/></marker></defs>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
    ]
    for index, line in enumerate(scene["title_lines"]):
        title_width = _text_width(draw, line, title_font)
        title_y = 42 + index * 54
        draw.text(((width - title_width) / 2, title_y), line, fill="black", font=title_font)
        svg.append(
            f'<text x="{width / 2}" y="{title_y + 34}" text-anchor="middle" font-size="44" '
            f'font-family="SimHei,sans-serif">{html.escape(line)}</text>'
        )
    mermaid = ["flowchart TD"]
    edge_labels = []
    node_ids = {}
    for index, (node_id, node) in enumerate(scene["nodes"].items(), 1):
        node_ids[node_id] = f"N{index}"
        safe_label = node["label"].replace('"', "'").replace("\n", "<br/>")
        mermaid.append(f'    {node_ids[node_id]}["{safe_label}"]')
    for edge in scene["edges"]:
        points = _points(scene, edge)
        dashed = bool(edge.get("dashed"))
        _arrow(draw, points, dashed)
        dash = ' stroke-dasharray="12 7"' if dashed else ""
        svg.append(
            f'<polyline points="{_svg_points(points)}" fill="none" stroke="black" '
            f'stroke-width="3"{dash} marker-end="url(#arrow)"/>'
        )
        link = "-.->" if dashed else "-->"
        label = f'|{str(edge.get("label") or "")}|' if edge.get("label") else ""
        mermaid.append(
            f'    {node_ids[edge["source"]]} {link} {label} {node_ids[edge["target"]]}'
        )
        if edge.get("label"):
            edge_labels.append(
                _edge_label_layout(scene, points, str(edge["label"]), draw, edge_labels)
            )

    colors = _GRAYSCALE_COLORS if color_mode == "grayscale" else _COLORS
    for node in scene["nodes"].values():
        color = colors.get(str(node.get("color") or "white").lower(), "#ffffff")
        dashed = bool(node.get("dashed"))
        draw.rounded_rectangle(
            (node["x"], node["y"], node["x"] + node["w"], node["y"] + node["h"]),
            radius=8,
            outline="black",
            width=3,
            fill=color,
        )
        if dashed:
            x = node["x"]
            y = node["y"]
            w = node["w"]
            h = node["h"]
            for start in range(int(x), int(x + w), 20):
                draw.line((start, y, min(start + 10, x + w), y), fill="white", width=5)
                draw.line((start, y + h, min(start + 10, x + w), y + h), fill="white", width=5)
            for start in range(int(y), int(y + h), 20):
                draw.line((x, start, x, min(start + 10, y + h)), fill="white", width=5)
                draw.line((x + w, start, x + w, min(start + 10, y + h)), fill="white", width=5)
        lines = _node_lines(node)
        line_height = 42
        text_y = node["cy"] - len(lines) * line_height / 2
        for line in lines:
            bounds = draw.textbbox((0, 0), line, font=_font(32))
            draw.text((node["cx"] - bounds[2] / 2, text_y), line, fill="black", font=_font(32))
            text_y += line_height
        dash = ' stroke-dasharray="12 7"' if dashed else ""
        svg.append(
            f'<rect x="{node["x"]:g}" y="{node["y"]:g}" width="{node["w"]:g}" height="{node["h"]:g}" '
            f'rx="8" fill="{color}" stroke="black" stroke-width="3"{dash}/>'
        )
        text_y = node["cy"] - len(lines) * line_height / 2 + 12
        for line in lines:
            svg.append(
                f'<text x="{node["cx"]:g}" y="{text_y:g}" text-anchor="middle" font-size="32" '
                f'font-family="SimHei,sans-serif">{html.escape(line)}</text>'
            )
            text_y += line_height
    for item in edge_labels:
        left, top, right, bottom = item["rect"]
        draw.rectangle((left, top, right, bottom), fill="white")
        svg.append(
            f'<rect x="{left:g}" y="{top:g}" width="{right - left:g}" height="{bottom - top:g}" fill="white"/>'
        )
        text_y = item["y"] - len(item["lines"]) * 32 / 2
        for line, line_width in zip(item["lines"], item["line_widths"]):
            draw.text(
                (item["x"] - line_width / 2, text_y), line, fill="black", font=item["font"],
            )
            svg.append(
                f'<text x="{item["x"]:g}" y="{text_y + 22:g}" text-anchor="middle" font-size="25" '
                f'font-family="SimHei,sans-serif">{html.escape(line)}</text>'
            )
            text_y += 32
    image.save(png_path, format="PNG", dpi=(300, 300))
    svg.append("</svg>")
    svg_path.write_text("\n".join(svg), encoding="utf-8")
    mmd_path.write_text("\n".join(mermaid) + "\n", encoding="utf-8")
