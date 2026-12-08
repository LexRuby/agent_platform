"""Content-free per-call metrics for ARK model requests."""

import json
import time
from typing import Any, AsyncGenerator

from app.chat_safety import _RUN_IDENTITY
from app.model_error_diagnostics import _field, summarize_request

_PATCH_MARKER = "_agentforge_call_metrics"


def request_metrics(messages: list[Any], tools: list[dict] | None) -> dict[str, Any]:
    features = summarize_request(messages)
    text_chars = 0
    for message in messages:
        content = _field(message, "content", []) or []
        if isinstance(content, str):
            text_chars += len(content)
            continue
        for block in content:
            if _field(block, "type") == "text":
                text_chars += len(str(_field(block, "text", "")))
    tool_names = [
        str(tool.get("function", {}).get("name") or tool.get("name"))
        for tool in tools or []
        if isinstance(tool, dict) and (tool.get("function", {}).get("name") or tool.get("name"))
    ]
    return {
        **features,
        "text_chars": text_chars,
        "tool_count": len(tools or []),
        "tool_names": tool_names,
        "tool_schema_bytes": len(json.dumps(
            tools or [], ensure_ascii=False, default=str,
        ).encode("utf-8")),
    }


def _usage(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    return {
        key: int(getattr(usage, key, 0) or 0)
        for key in ("input_tokens", "output_tokens", "cache_input_tokens")
    }


def _log(model_name: str, started: float, status: str, request: dict, response: Any = None) -> None:
    print(
        "model_call " + json.dumps({
            "model": model_name,
            "status": status,
            "seconds": round(time.perf_counter() - started, 3),
            **request,
            "usage": _usage(response) if response is not None else {},
        }, ensure_ascii=False),
        flush=True,
    )


def patch_ark_call_metrics() -> None:
    """Emit one safe JSON record per completed call, including streamed calls."""
    from app.ark_credential import ArkChatModel

    original = ArkChatModel._call_api
    if getattr(original, _PATCH_MARKER, False):
        return

    async def call_with_metrics(
        self: Any,
        model_name: str,
        messages: list[Any],
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        **generate_kwargs: Any,
    ) -> Any:
        started = time.perf_counter()
        features = request_metrics(messages, tools)
        identity = _RUN_IDENTITY.get()
        if identity:
            features["session_id"], features["agent_id"] = identity
        try:
            result = await original(
                self, model_name, messages, tools, tool_choice, **generate_kwargs,
            )
        except Exception:
            _log(model_name, started, "error", features)
            raise
        if hasattr(result, "__aiter__"):
            return _measure_stream(model_name, started, features, result)
        _log(model_name, started, "completed", features, result)
        return result

    async def _measure_stream(
        model_name: str,
        started: float,
        features: dict,
        stream: AsyncGenerator,
    ) -> AsyncGenerator:
        last = None
        status = "completed"
        try:
            async for chunk in stream:
                last = chunk
                yield chunk
        except Exception:
            status = "error"
            raise
        finally:
            _log(model_name, started, status, features, last)

    setattr(call_with_metrics, _PATCH_MARKER, True)
    ArkChatModel._call_api = call_with_metrics
