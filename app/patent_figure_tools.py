"""Workspace-confined tools for deterministic patent figure delivery."""

import json
import logging
from pathlib import Path
from typing import Any

from agentscope.message import TextBlock
from agentscope.permission import PermissionBehavior, PermissionContext, PermissionDecision
from agentscope.tool import ToolBase, ToolChunk

from .patent_figures import build_patent_document, refine_figure_package, render_figure_package

_logger = logging.getLogger("agentforge.patent.figures")
_FIGURE_PROMPT_MARKERS = (
    "你是「专利公式图表智能体」",
    "你是「专利具体实施方式智能体」",
    "你是「专利说明书摘要智能体」",
    "你是「专利权利要求智能体」",
)


def has_patent_figure_profile(prompt: str) -> bool:
    return any(marker in prompt for marker in _FIGURE_PROMPT_MARKERS)


def patent_figure_tool_specs() -> list[tuple[str, str]]:
    return [
        (RenderPatentFigures.name, RenderPatentFigures.description),
        (RefinePatentFigure.name, RefinePatentFigure.description),
        (BuildPatentDocx.name, BuildPatentDocx.description),
    ]


def _result(payload: dict[str, Any]) -> ToolChunk:
    return ToolChunk(content=[TextBlock(text=json.dumps(payload, ensure_ascii=False))])


class _WorkspaceArtifactTool(ToolBase):
    is_concurrency_safe = False
    is_read_only = False

    def __init__(self, workdir: Path):
        super().__init__()
        self._workdir = workdir.resolve()

    async def check_permissions(
        self,
        tool_input: dict,
        context: PermissionContext,
    ) -> PermissionDecision:
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="Deterministic generation confined to the current workspace outputs.",
        )


class RenderPatentFigures(_WorkspaceArtifactTool):
    name = "render_patent_figures"
    description = (
        "在当前工作区实际生成专利附图，直接落盘 PNG（300 DPI）、SVG、"
        "Mermaid .mmd 源文件、附图说明和 figure_manifest.json。"
        "每幅图必须给出连续 number、title、steps（或 nodes/edges）和对应 embodiments；"
        "abstract=true 指定摘要附图。只返回路径与校验结果，不把图片塞回上下文。"
    )
    input_schema = {
        "type": "object",
        "properties": {
            "case_name": {"type": "string", "description": "案件目录名，不得包含路径分隔符。"},
            "color_mode": {
                "type": "string",
                "enum": ["grayscale"],
                "description": "专利递交附图固定使用纯黑白，必须传 grayscale；省略时也默认 grayscale。",
            },
            "figures": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "number": {"type": "integer", "minimum": 1},
                        "title": {"type": "string"},
                        "kind": {"type": "string"},
                        "steps": {"type": "array", "items": {"type": "string"}},
                        "nodes": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string"},
                                    "label": {"type": "string"},
                                    "row": {"type": "integer", "minimum": 1},
                                    "column": {"type": "integer", "minimum": 1},
                                    "row_span": {"type": "integer", "minimum": 1},
                                    "col_span": {"type": "integer", "minimum": 1},
                                    "color": {"type": "string", "enum": ["white", "blue", "green", "orange", "purple", "gray"]},
                                    "dashed": {"type": "boolean"},
                                },
                                "required": ["id", "label", "row", "column"],
                            },
                        },
                        "edges": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "source": {"type": "string"},
                                    "target": {"type": "string"},
                                    "label": {"type": "string"},
                                    "dashed": {"type": "boolean"},
                                    "route": {"type": "string", "enum": ["orth", "direct", "left", "right"]},
                                },
                                "required": ["source", "target"],
                            },
                        },
                        "embodiments": {"type": "array", "items": {"type": "string"}},
                        "abstract": {"type": "boolean"},
                    },
                    "required": ["number", "title", "embodiments"],
                },
            },
        },
        "required": ["case_name", "figures"],
    }

    async def call(self, **kwargs: Any) -> ToolChunk:
        try:
            return _result(render_figure_package(self._workdir, kwargs))
        except (OSError, ValueError, TypeError) as exc:
            return _result({"ok": False, "error": str(exc), "tool": self.name})


class RefinePatentFigure(_WorkspaceArtifactTool):
    name = "refine_patent_figure"
    description = (
        "只优化 figure_manifest.json 中指定 figure_number 的一幅附图，保持其他附图不变，"
        "并自动重建清单中记录的同一份 DOCX。先读取清单，把该图需要保留的字段和修改后的 "
        "steps 或 nodes/edges 一并放入 figure；不得重新生成整套附图。"
    )
    input_schema = {
        "type": "object",
        "properties": {
            "manifest_path": {"type": "string", "description": "工作区内的 figure_manifest.json 相对路径。"},
            "figure_number": {"type": "integer", "minimum": 1},
            "figure": {
                "type": "object",
                "description": "指定图的更新字段，使用与 render_patent_figures 相同的 title/kind/steps/nodes/edges/embodiments/abstract 结构；未提供的字段保留原值。",
            },
        },
        "required": ["manifest_path", "figure_number", "figure"],
    }

    async def call(self, **kwargs: Any) -> ToolChunk:
        try:
            return _result(refine_figure_package(self._workdir, kwargs))
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return _result({"ok": False, "error": str(exc), "tool": self.name})


class BuildPatentDocx(_WorkspaceArtifactTool):
    name = "build_patent_docx"
    description = (
        "把工作区内的 Markdown 说明书和 render_patent_figures 生成的清单"
        "组装为含实际附图的 DOCX。source_path、manifest_path 均为工作区相对路径；"
        "output_path 可选。DOCX 同时记录 Mermaid/SVG 可编辑源文件位置。"
    )
    input_schema = {
        "type": "object",
        "properties": {
            "source_path": {"type": "string"},
            "manifest_path": {"type": "string"},
            "output_path": {"type": "string"},
        },
        "required": ["source_path", "manifest_path"],
    }

    async def call(self, **kwargs: Any) -> ToolChunk:
        try:
            return _result(build_patent_document(self._workdir, kwargs))
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return _result({"ok": False, "error": str(exc), "tool": self.name})


async def patent_figure_tools_for_agent(
    storage: Any,
    workspace_manager: Any,
    user_id: str,
    agent_id: str,
    session_id: str,
) -> list[ToolBase]:
    try:
        record = await storage.get_agent(user_id, agent_id)
        prompt = getattr(getattr(record, "data", None), "system_prompt", "") or ""
        if not has_patent_figure_profile(prompt):
            return []
        session = await storage.get_session(user_id, agent_id, session_id)
        workspace_id = getattr(getattr(session, "config", None), "workspace_id", None)
        workspace = await workspace_manager.get_workspace(
            user_id, agent_id, session_id, workspace_id,
        )
        workdir = Path(workspace.workdir)
        return [RenderPatentFigures(workdir), RefinePatentFigure(workdir), BuildPatentDocx(workdir)]
    except Exception:  # noqa: BLE001 — optional tools must not block chat assembly
        _logger.exception("专利附图工具装配失败: user=%s agent=%s", user_id, agent_id)
        return []
