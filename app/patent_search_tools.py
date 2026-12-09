"""专利写作智能体的默认检索与质量检查工具。

AgentScope 的 MCP 资源按会话工作区装配，无法保证新会话默认携带。
本模块复用现有 ``mcp_registry/patent_search.json`` 的工具定义和后端
路由，把专利/期刊检索作为标记过的专利写作智能体的原生只读工具。
"""

import asyncio
import json
from pathlib import Path
from typing import Any

from agentscope.message import TextBlock
from agentscope.permission import (
    PermissionBehavior,
    PermissionContext,
    PermissionDecision,
)
from agentscope.tool import ToolBase, ToolChunk

from .smart_writing import (
    RequestLimitError,
    call_backend,
    load_tools,
    normalize_backend_arguments,
)

PATENT_AGENT_PROFILE_MARKER = "agentforge-profile: patent-drafting"
PATENT_EXTRACTION_PROFILE_MARKER = "agentforge-profile: patent-technology-extraction"
PATENT_ANALYSIS_PROFILE_MARKER = "agentforge-profile: patent-technology-analysis"

_REGISTRY_PATH = (
    Path(__file__).resolve().parent.parent
    / "mcp_registry"
    / "patent_search.json"
)
_DEFAULT_TOOL_NAMES = (
    "search_patents",
    "search_by_principle",
    "get_patent_details",
    "search_journals",
)
_SINGLE_SEARCH_AGENT_MARKERS = (
    "你是「专利背景技术智能体」",
    "你是「专利发明内容智能体」",
    "你是「专利具体实施方式智能体」",
    "你是「专利权利要求智能体」",
    "你是「专利划界检索智能体」",
)

# search_patents / search_by_principle 返回的每条专利含 90+ 字段（scies_dict、
# desc_detail、claimsIndList 等正文级大字段），整篇灌回会把单轮上下文撑到几十万
# token，拖慢并推高成本。写作智能体检索只需标题/摘要/技术语义句/背景原文等初筛
# 证据，正文与权利要求原文由 get_patent_details 按需精确取。这里只保留写作相关
# 的轻量字段，把检索结果体量降低约一个数量级。
_SEARCH_KEEP_FIELDS = {
    "pubid",
    "title",
    "abst",
    "tech_field_sent",
    "tech_problem_sent",
    "tech_method_sent",
    "tech_performance_sent",
    "desc_background",
    "applicantFirst",
    "pubDate",
    "appYear",
    "mainIpc",
    "ipcList",
    "eff_1",
    "eff_2",
    "eff_3",
    "patType",
    "country",
}


def _trim_patent_list(payload: dict) -> dict:
    """把检索命中的专利列表裁剪到写作相关的轻量字段，控制上下文体量。"""
    if not isinstance(payload, dict):
        return payload
    data = payload.get("data")
    if not isinstance(data, list):
        return payload
    trimmed = []
    for patent in data:
        if not isinstance(patent, dict):
            trimmed.append(patent)
            continue
        trimmed.append({k: patent[k] for k in patent if k in _SEARCH_KEEP_FIELDS})
    return {**payload, "data": trimmed}


# 后端 get_patent_details 不按 data_source 过滤，整篇返回 90+ 字段（desc_detail、
# scies_dict 等正文级大字段）。这里按调用方显式请求的字段裁剪，把别名映射到后端
# 真实字段名（如 "claims" → "claimsIndList"），仅保留 pubid + 请求字段。
_DETAIL_FIELD_ALIASES = {
    "claims": "claimsIndList",
    "claim": "claimsIndList",
    "abstract": "abst",
    "background": "desc_background",
    "detail": "desc_detail",
}


def _trim_detail_patents(payload: dict, requested_fields: set[str] | None) -> dict:
    """把专利详情列表裁剪到调用方请求的字段 + pubid。"""
    if not isinstance(payload, dict) or not requested_fields:
        return payload
    data = payload.get("data")
    patents = data.get("patents") if isinstance(data, dict) else None
    if not isinstance(patents, list):
        return payload
    keep = {"pubid"} | {
        _DETAIL_FIELD_ALIASES.get(field, field) for field in requested_fields
    }
    trimmed = []
    for patent in patents:
        if not isinstance(patent, dict):
            trimmed.append(patent)
            continue
        trimmed.append({k: patent[k] for k in patent if k in keep})
    return {**payload, "data": {**data, "patents": trimmed}}


def _tool_specs() -> dict[str, dict]:
    return {tool["name"]: tool for tool in load_tools(_REGISTRY_PATH)}


class PatentRegistrySearchTool(ToolBase):
    """把现有专利检索注册包中的一个工具装配为 AgentScope 工具。"""

    is_concurrency_safe = True
    is_read_only = True

    def __init__(
        self,
        spec: dict,
        evidence_cache: dict[str, dict],
        search_budget: int | None = None,
    ) -> None:
        super().__init__()
        self._spec = spec
        self._evidence_cache = evidence_cache
        self._search_budget = search_budget
        self._search_call_count = 0
        self._last_search_payload: dict | None = None
        self._backend_unavailable = False
        self._search_lock = asyncio.Lock()
        self._search_cache: dict[str, dict] = {}
        self._detail_lock = asyncio.Lock()
        self._detail_cache: dict[tuple[str, str], dict] = {}
        self.name = spec["name"]
        self.description = spec["description"]
        self.input_schema = spec["inputSchema"]

    async def check_permissions(
        self,
        tool_input: dict,
        context: PermissionContext,
    ) -> PermissionDecision:
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="Read-only patent prior-art search.",
        )

    async def _cached_search(self, kwargs: dict[str, Any]) -> dict:
        key = json.dumps(kwargs, ensure_ascii=False, sort_keys=True, default=str)
        async with self._search_lock:
            cached = self._search_cache.get(key)
            if cached is not None:
                return {**cached, "cache_hit": True}
            payload = await call_backend(self._spec, kwargs)
            self._search_cache[key] = payload
            return payload

    async def call(self, **kwargs: Any) -> ToolChunk:
        detail_fields: set[str] | None = None
        if self.name == "search_patents" and self._search_budget is not None:
            if self._search_call_count >= self._search_budget:
                payload = self._last_search_payload or {"data": []}
                payload = {
                    **payload,
                    "warning": "本会话检索预算已用完，未访问远端；请基于已有结果完成交付。",
                    "budget_exceeded": True,
                }
                return ToolChunk(content=[TextBlock(text=json.dumps(payload, ensure_ascii=False))])
            self._search_call_count += 1
        payload = (
            await self._cached_search(kwargs)
            if self.name in ("search_patents", "search_by_principle", "search_journals")
            else None
        )
        if self.name == "search_patents":
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                for patent in data:
                    if not isinstance(patent, dict):
                        continue
                    pubid = str(patent.get("pubid") or "")
                    if pubid:
                        self._evidence_cache[pubid.upper()] = patent
        elif self.name == "get_patent_details":
            async with self._detail_lock:
                normalized = normalize_backend_arguments(self.name, kwargs)
                requested_fields = set(normalized["data_source"])
                detail_fields = requested_fields
                source = str(normalized.get("patent_source") or "")
                requested_ids = [str(item) for item in normalized["pubids"]]
                cached, missing = self._split_cached_details(
                    source,
                    requested_ids,
                    requested_fields,
                )
                if self._backend_unavailable:
                    payload = self._fallback_details(
                        normalized,
                        "本会话此前已确认专利详情库不可用，已停止继续请求 30020",
                    )
                elif not missing:
                    payload = {
                        "data": {"patents": self._ordered_patents(requested_ids, cached)},
                        "cache_hit": True,
                    }
                else:
                    try:
                        remote_args = dict(normalized)
                        remote_args["pubids"] = missing
                        payload = await call_backend(self._spec, remote_args)
                    except RequestLimitError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - 熔断远端详情服务
                        self._backend_unavailable = True
                        payload = self._fallback_details(
                            normalized,
                            f"专利详情服务调用失败：{exc}",
                        )
                data = payload.get("data") if isinstance(payload, dict) else None
                err = data.get("err_msg") if isinstance(data, dict) else None
                if err:
                    self._backend_unavailable = True
                    payload = self._fallback_details(
                        normalized,
                        f"专利详情库返回“{err}”",
                    )
                elif missing:
                    fresh = self._cache_detail_payload(source, payload)
                    combined = {**cached, **fresh}
                    if isinstance(data, dict) and isinstance(data.get("patents"), list):
                        payload = dict(payload)
                        payload["data"] = dict(data)
                        payload["data"]["patents"] = self._ordered_patents(
                            requested_ids,
                            combined,
                        )
        elif payload is None:
            payload = await call_backend(self._spec, kwargs)
        if self.name in ("search_patents", "search_by_principle"):
            payload = _trim_patent_list(payload)
            if self.name == "search_patents":
                self._last_search_payload = payload
        elif self.name == "get_patent_details":
            payload = _trim_detail_patents(payload, detail_fields)
        text = json.dumps(payload, ensure_ascii=False)
        return ToolChunk(content=[TextBlock(text=text)])

    def _split_cached_details(
        self,
        source: str,
        pubids: list[str],
        requested_fields: set[str],
    ) -> tuple[dict[str, dict], list[str]]:
        cached: dict[str, dict] = {}
        missing: list[str] = []
        for pubid in pubids:
            patent = self._detail_cache.get((source, pubid.upper()))
            if patent is not None and requested_fields <= patent.keys():
                cached[pubid.upper()] = patent
            else:
                missing.append(pubid)
        return cached, missing

    def _cache_detail_payload(self, source: str, payload: dict) -> dict[str, dict]:
        data = payload.get("data") if isinstance(payload, dict) else None
        patents = data.get("patents") if isinstance(data, dict) else None
        cached: dict[str, dict] = {}
        if not isinstance(patents, list):
            return cached
        for patent in patents:
            if not isinstance(patent, dict):
                continue
            pubid = str(patent.get("pubid") or "").upper()
            if not pubid:
                continue
            key = (source, pubid)
            merged = {**self._detail_cache.get(key, {}), **patent}
            self._detail_cache[key] = merged
            cached[pubid] = merged
        return cached

    @staticmethod
    def _ordered_patents(pubids: list[str], patents: dict[str, dict]) -> list[dict]:
        return [patents[item.upper()] for item in pubids if item.upper() in patents]

    def _fallback_details(self, kwargs: dict, reason: str) -> dict:
        requested = [str(item).upper() for item in kwargs.get("pubids", [])]
        fallback = []
        for pubid in requested:
            detail = self._detail_cache.get(
                (str(kwargs.get("patent_source") or ""), pubid),
            )
            if detail is not None:
                fallback.append(detail)
                continue
            candidates = (pubid, pubid.removesuffix("A"), f"{pubid}A")
            cached = next(
                (
                    self._evidence_cache[key]
                    for key in candidates
                    if key in self._evidence_cache
                ),
                None,
            )
            if cached is not None:
                fallback.append(cached)
        return {
            "data": {"patents": fallback},
            "warning": (
                f"{reason}。已降级使用本轮 search_patents 返回的摘要、"
                "权利要求和说明书字段；这些材料只能作为检索初筛证据。"
            ),
            "evidence_level": "search_result_fallback",
            "circuit_open": self._backend_unavailable,
        }


async def patent_search_tools_for_agent(
    storage: Any,
    user_id: str,
    agent_id: str,
) -> list[ToolBase]:
    """带专利 profile 标识的智能体，每个会话自动获得基础工具。"""
    try:
        record = await storage.get_agent(user_id, agent_id)
        prompt = getattr(getattr(record, "data", None), "system_prompt", "")
    except Exception:  # noqa: BLE001 - 工具装配失败不应阻断整个会话
        return []
    prompt = prompt or ""
    if PATENT_EXTRACTION_PROFILE_MARKER in prompt:
        # 提取小A只处理用户提交的批次，避免无关检索拖慢流式输出。
        return []
    if not any(marker in prompt for marker in (
        PATENT_AGENT_PROFILE_MARKER,
        PATENT_ANALYSIS_PROFILE_MARKER,
    )):
        return []
    specs = _tool_specs()
    evidence_cache: dict[str, dict] = {}
    from .patent_quality_tools import patent_quality_tools

    single_search_agent = any(marker in prompt for marker in _SINGLE_SEARCH_AGENT_MARKERS)
    tools = [
        *(
            PatentRegistrySearchTool(
                specs[name],
                evidence_cache,
                search_budget=1 if name == "search_patents" and single_search_agent else None,
            )
            for name in _DEFAULT_TOOL_NAMES
        ),
        *patent_quality_tools(),
    ]
    if PATENT_ANALYSIS_PROFILE_MARKER in prompt:
        from .anysearch_tools import AnySearchTool

        tools.append(AnySearchTool())
    return tools
