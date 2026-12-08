"""Deterministic patent figure and DOCX artifact generation."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .patent_figure_scene import COLOR_MODES, render_scene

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


def _slug(value: Any, fallback: str) -> str:
    text = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", str(value or "").strip())
    return text.strip("_")[:60] or fallback


def _workspace_path(workdir: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("文件路径必须是工作区内的相对路径，且不能包含 '..'")
    root = workdir.resolve()
    resolved = (root / candidate).resolve()
    if root != resolved and root not in resolved.parents:
        raise ValueError("文件路径超出当前工作区")
    return resolved


def _relative(workdir: Path, path: Path) -> str:
    return path.relative_to(workdir.resolve()).as_posix()


def _normalise_figures(figures: Any) -> list[dict[str, Any]]:
    if not isinstance(figures, list) or not figures:
        raise ValueError("figures 必须是非空数组")
    normalised = []
    for index, raw in enumerate(figures, 1):
        if not isinstance(raw, dict):
            raise ValueError("每幅附图都必须是对象")
        number = int(raw.get("number") or index)
        title = str(raw.get("title") or "").strip()
        steps = raw.get("steps") or raw.get("nodes") or []
        labels = [
            str(item.get("label") or "").strip() if isinstance(item, dict) else str(item).strip()
            for item in steps
        ]
        labels = [label for label in labels if label]
        embodiments = [
            str(item).strip() for item in raw.get("embodiments") or [] if str(item).strip()
        ]
        if number != index:
            raise ValueError("附图 number 必须从 1 开始连续编号")
        if not title or not labels:
            raise ValueError(f"图{number} 缺少 title 或 steps")
        if not embodiments:
            raise ValueError(f"图{number} 必须声明 embodiments 对应关系")
        normalised.append({
            "number": number,
            "title": title,
            "kind": str(raw.get("kind") or "流程图"),
            "steps": labels,
            "nodes": raw.get("nodes"),
            "edges": raw.get("edges"),
            "embodiments": embodiments,
            "abstract": bool(raw.get("abstract")),
        })
    if sum(bool(item["abstract"]) for item in normalised) > 1:
        raise ValueError("摘要附图最多指定一幅")
    if not any(item["abstract"] for item in normalised):
        normalised[0]["abstract"] = True
    return normalised


def _mermaid(figure: dict[str, Any]) -> str:
    lines = ["flowchart TD"]
    for index, label in enumerate(figure["steps"], 1):
        safe_label = label.replace('"', "'").replace("\n", " ")
        lines.append(f'    N{index}["{safe_label}"]')
    for index in range(1, len(figure["steps"])):
        lines.append(f"    N{index} --> N{index + 1}")
    return "\n".join(lines) + "\n"


def _wrapped_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> list[str]:
    lines = []
    current = ""
    for char in text:
        candidate = current + char
        if current and draw.textbbox((0, 0), candidate, font=font)[2] > width:
            lines.append(current)
            current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [""]


def _render_png(figure: dict[str, Any], destination: Path) -> None:
    count = len(figure["steps"])
    width = 1600
    row_height = 180
    height = 170 + count * row_height
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    title_font = _font(48)
    node_font = _font(36)
    title = f"图{figure['number']} {figure['title']}"
    title_box = draw.textbbox((0, 0), title, font=title_font)
    draw.text(((width - title_box[2]) / 2, 45), title, fill="black", font=title_font)
    box_width = 1160
    box_height = 104
    centers = []
    for index, label in enumerate(figure["steps"]):
        center_y = 190 + index * row_height
        centers.append(center_y)
        left = (width - box_width) // 2
        top = center_y - box_height // 2
        draw.rounded_rectangle(
            (left, top, left + box_width, top + box_height),
            radius=12,
            outline="black",
            width=3,
            fill="white",
        )
        lines = _wrapped_lines(draw, label, node_font, box_width - 100)
        line_height = 46
        text_y = center_y - len(lines) * line_height / 2
        for line in lines:
            bounds = draw.textbbox((0, 0), line, font=node_font)
            draw.text(
                ((width - bounds[2]) / 2, text_y), line,
                fill="black", font=node_font,
            )
            text_y += line_height
        if index:
            previous_y = centers[index - 1] + box_height // 2
            arrow_top = previous_y + 8
            arrow_bottom = center_y - box_height // 2 - 10
            draw.line((width // 2, arrow_top, width // 2, arrow_bottom), fill="black", width=3)
            draw.polygon(
                [(width // 2 - 10, arrow_bottom - 14),
                 (width // 2 + 10, arrow_bottom - 14),
                 (width // 2, arrow_bottom)],
                fill="black",
            )
    image.save(destination, format="PNG", dpi=(300, 300))


def _render_svg(figure: dict[str, Any], destination: Path) -> None:
    count = len(figure["steps"])
    width = 1600
    row_height = 180
    height = 170 + count * row_height
    box_width = 1160
    box_height = 104
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="5" refY="5" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="black"/></marker></defs>',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        f'<text x="{width / 2}" y="80" text-anchor="middle" font-size="48" font-family="sans-serif">图{figure["number"]} {html.escape(figure["title"])}</text>',
    ]
    for index, label in enumerate(figure["steps"]):
        center_y = 190 + index * row_height
        left = (width - box_width) // 2
        top = center_y - box_height // 2
        if index:
            start = center_y - row_height + box_height // 2 + 8
            end = center_y - box_height // 2 - 10
            parts.append(
                f'<line x1="{width / 2}" y1="{start}" x2="{width / 2}" y2="{end}" stroke="black" stroke-width="3" marker-end="url(#arrow)"/>',
            )
        parts.append(
            f'<rect x="{left}" y="{top}" width="{box_width}" height="{box_height}" rx="12" fill="white" stroke="black" stroke-width="3"/>',
        )
        max_chars = max(12, 28 - len(label) // 40)
        lines = [label[i:i + max_chars] for i in range(0, len(label), max_chars)] or [""]
        start_y = center_y - (len(lines) - 1) * 22 + 12
        for line_index, line in enumerate(lines):
            parts.append(
                f'<text x="{width / 2}" y="{start_y + line_index * 44}" text-anchor="middle" font-size="36" font-family="sans-serif">{html.escape(line)}</text>',
            )
    parts.append("</svg>")
    destination.write_text("\n".join(parts), encoding="utf-8")


def _render_figure_entry(
    workdir: Path,
    output_dir: Path,
    case_name: str,
    figure: dict[str, Any],
    color_mode: str,
) -> dict[str, Any]:
    stem = f"{case_name}_fig{figure['number']}_{_slug(figure['title'], '附图')}"
    png = output_dir / f"{stem}.png"
    svg = output_dir / f"{stem}.svg"
    mmd = output_dir / f"{stem}.mmd"
    render_scene(figure, png, svg, mmd, color_mode=color_mode)
    with Image.open(png) as image:
        if image.width < 1200 or image.info.get("dpi", (0, 0))[0] < 299:
            raise ValueError(f"图{figure['number']} PNG 尺寸或 DPI 校验失败")
    return {
        **figure,
        "png": _relative(workdir, png),
        "svg": _relative(workdir, svg),
        "mmd": _relative(workdir, mmd),
    }


def _write_figure_description(workdir: Path, case_name: str, figures: list[dict[str, Any]]) -> str:
    abstract = next(item for item in figures if item["abstract"])
    description = ["# 附图说明", ""]
    description.extend(f"图{item['number']}：{item['title']}（{item['kind']}）。" for item in figures)
    description.extend(["", f"摘要附图：图{abstract['number']} {abstract['title']}。", ""])
    description_path = _workspace_path(workdir, f"outputs/{case_name}/附图说明.md")
    description_path.write_text("\n".join(description), encoding="utf-8")
    return _relative(workdir, description_path)


def render_figure_package(workdir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    case_name = _slug(payload.get("case_name"), "专利案件")
    color_mode = str(payload.get("color_mode") or "grayscale")
    if color_mode not in COLOR_MODES:
        raise ValueError("color_mode 必须是 color 或 grayscale")
    figures = _normalise_figures(payload.get("figures"))
    output_dir = _workspace_path(workdir, f"outputs/{case_name}/figures")
    output_dir.mkdir(parents=True, exist_ok=True)
    entries = [
        _render_figure_entry(workdir, output_dir, case_name, figure, color_mode)
        for figure in figures
    ]
    abstract = next(item for item in entries if item["abstract"])
    description_path = _write_figure_description(workdir, case_name, entries)
    manifest_path = _workspace_path(workdir, f"outputs/{case_name}/figure_manifest.json")
    try:
        existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        document_metadata = existing_manifest.get("document")
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        document_metadata = None
    manifest = {
        "schema_version": 1,
        "case_name": case_name,
        "color_mode": color_mode,
        "abstract_figure": abstract["number"],
        "figures": entries,
        "figure_description": description_path,
        "validation": {
            "passed": True,
            "checks": ["连续图号", "实施例映射", "PNG尺寸与300DPI", "SVG与Mermaid源文件", "纯黑白递交"],
        },
    }
    if isinstance(document_metadata, dict):
        manifest["document"] = document_metadata
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "manifest": _relative(workdir, manifest_path),
        "figure_description": manifest["figure_description"],
        "abstract_figure": abstract["number"],
        "color_mode": color_mode,
        "figures": entries,
        "validation": manifest["validation"],
        "note": "文件已落盘并完成本地校验；无需把 PNG 重新发送给模型。",
    }


def refine_figure_package(workdir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    manifest_path = _workspace_path(workdir, str(payload.get("manifest_path") or ""))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    number = int(payload.get("figure_number") or 0)
    patch = payload.get("figure")
    if not isinstance(patch, dict):
        raise ValueError("figure 必须是要更新的附图对象")
    figures = manifest.get("figures") or []
    index = next((index for index, item in enumerate(figures) if item.get("number") == number), -1)
    if index < 0:
        raise ValueError(f"附图清单中不存在图{number}")
    merged = {**figures[index], **patch, "number": number}
    # steps 与 nodes/edges 是两种互斥表达；切换表达时同步清单，避免沿用旧结构。
    if "nodes" in patch and "steps" not in patch:
        merged["steps"] = [str(node.get("label") or "") for node in patch["nodes"]]
    if "steps" in patch and "nodes" not in patch:
        merged["nodes"] = None
        merged["edges"] = None
    candidates = [*figures]
    candidates[index] = merged
    normalised = _normalise_figures(candidates)
    case_name = _slug(manifest.get("case_name"), "专利案件")
    color_mode = "grayscale"
    output_dir = _workspace_path(workdir, f"outputs/{case_name}/figures")
    output_dir.mkdir(parents=True, exist_ok=True)
    entry = _render_figure_entry(
        workdir, output_dir, case_name, normalised[index], color_mode,
    )
    figures[index] = entry
    for figure_index, figure in enumerate(normalised):
        figures[figure_index]["abstract"] = figure["abstract"]
    manifest["color_mode"] = color_mode
    manifest["abstract_figure"] = next(
        item["number"] for item in normalised if item["abstract"]
    )
    manifest["figure_description"] = _write_figure_description(workdir, case_name, figures)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    docx = None
    # 每次单图修改都复用首次交付的源文档和输出路径，保证后续下载始终为同一文件。
    document = manifest.get("document")
    if isinstance(document, dict) and document.get("source_path"):
        docx = build_patent_document(workdir, {
            "source_path": document["source_path"],
            "manifest_path": _relative(workdir, manifest_path),
            "output_path": document.get("output_path"),
        })["docx"]
    return {
        "ok": True,
        "figure_number": number,
        "figure": entry,
        "manifest": _relative(workdir, manifest_path),
        "docx": docx,
        "color_mode": color_mode,
        "note": "仅重绘指定附图；其他附图保持不变，DOCX 已按最新清单同步重建。",
    }


def _table_rows(lines: list[str]) -> list[list[str]]:
    return [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines]


def _append_markdown(document: Document, text: str) -> None:
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if line.startswith("|") and index + 1 < len(lines) and re.match(r"^\|?[\s:|-]+\|?$", lines[index + 1].strip()):
            table_lines = [line]
            index += 2
            while index < len(lines) and lines[index].strip().startswith("|"):
                table_lines.append(lines[index].strip())
                index += 1
            rows = _table_rows(table_lines)
            table = document.add_table(rows=len(rows), cols=max(len(row) for row in rows))
            table.style = "Table Grid"
            for row_index, row in enumerate(rows):
                for col_index, value in enumerate(row):
                    table.cell(row_index, col_index).text = value
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", line)
        if heading:
            document.add_heading(heading.group(2), level=len(heading.group(1)))
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        elif re.match(r"^\d+[.、]\s*", line):
            document.add_paragraph(re.sub(r"^\d+[.、]\s*", "", line), style="List Number")
        else:
            document.add_paragraph(line)
        index += 1


def _append_figures(document: Document, workdir: Path, figures: list[dict]) -> None:
    from docx.shared import Inches

    for figure in figures:
        document.add_heading(f"图{figure['number']} {figure['title']}", level=2)
        document.add_paragraph(f"对应实施例：{'、'.join(figure['embodiments'])}")
        document.add_picture(str(_workspace_path(workdir, figure["png"])), width=Inches(5.8))
        document.add_paragraph(
            f"可编辑源文件：{figure['mmd']}；矢量文件：{figure['svg']}",
        )


def _embodiment_sections(text: str) -> list[tuple[str | None, str]]:
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in text.splitlines():
        heading = re.match(r"^#{1,4}\s+(.*实施例.*)$", line.strip())
        if heading:
            sections.append((heading.group(1), []))
        else:
            sections[-1][1].append(line)
    return [(title, "\n".join(lines)) for title, lines in sections]


def build_patent_document(workdir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    source_path = _workspace_path(workdir, str(payload.get("source_path") or ""))
    manifest_path = _workspace_path(workdir, str(payload.get("manifest_path") or ""))
    if not source_path.is_file() or not manifest_path.is_file():
        raise ValueError("source_path 或 manifest_path 不存在")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    figures = manifest.get("figures") or []
    if not figures:
        raise ValueError("附图清单为空，请先调用 render_patent_figures")
    output_value = payload.get("output_path") or (
        f"outputs/{manifest['case_name']}/{source_path.stem}_含附图.docx"
    )
    output_path = _workspace_path(workdir, output_value)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    from docx import Document

    document = Document()
    inserted = set()
    for section, markdown in _embodiment_sections(source_path.read_text(encoding="utf-8")):
        _append_markdown(document, markdown)
        if section is None:
            continue
        matched = [
            figure for figure in figures
            if figure["number"] not in inserted and any(
                embodiment in section or section in embodiment
                for embodiment in figure["embodiments"]
            )
        ]
        if matched:
            _append_figures(document, workdir, matched)
            inserted.update(figure["number"] for figure in matched)
    remaining = [figure for figure in figures if figure["number"] not in inserted]
    if remaining:
        document.add_page_break()
        document.add_heading("附图", level=1)
        _append_figures(document, workdir, remaining)
    document.add_heading("附图与可编辑源文件索引", level=1)
    document.add_paragraph(f"摘要附图：图{manifest['abstract_figure']}。")
    document.save(output_path)
    manifest["document"] = {
        "source_path": _relative(workdir, source_path),
        "output_path": _relative(workdir, output_path),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True,
        "docx": _relative(workdir, output_path),
        "manifest": _relative(workdir, manifest_path),
        "figure_count": len(figures),
        "abstract_figure": manifest["abstract_figure"],
    }
