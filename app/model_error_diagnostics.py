"""Safe request diagnostics for rejected ARK model calls."""

import logging
from collections import Counter
from typing import Any

from app.chat_error_diagnostics import _safe_error_text

_logger = logging.getLogger("agentforge.model")
_PATCH_MARKER = "_agentforge_bad_request_diagnostics"


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def summarize_request(messages: list[Any]) -> dict[str, Any]:
    """Count request shapes without retaining text, URLs, or image data."""
    roles: Counter[str] = Counter()
    images = 0
    image_base64_chars = 0
    for message in messages:
        roles[str(_field(message, "role", "unknown"))] += 1
        for block in _field(message, "content", []) or []:
            if _field(block, "type") != "data":
                continue
            source = _field(block, "source")
            media_type = str(_field(source, "media_type", ""))
            if not media_type.startswith("image/"):
                continue
            images += 1
            if _field(source, "type") == "base64":
                image_base64_chars += len(str(_field(source, "data", "")))
    return {
        "message_count": len(messages),
        "roles": dict(sorted(roles.items())),
        "image_count": images,
        "image_base64_chars": image_base64_chars,
    }


def patch_ark_model_diagnostics() -> None:
    """Log safe request features when ARK rejects a call, then re-raise."""
    import openai

    from app.ark_credential import ArkChatModel

    original = ArkChatModel._call_api
    if getattr(original, _PATCH_MARKER, False):
        return

    async def call_with_diagnostics(
        self: Any,
        model_name: str,
        messages: list[Any],
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        **generate_kwargs: Any,
    ) -> Any:
        try:
            return await original(
                self,
                model_name,
                messages,
                tools,
                tool_choice,
                **generate_kwargs,
            )
        except openai.BadRequestError as error:
            features = summarize_request(messages)
            _logger.error(
                "ARK rejected model request model=%r messages=%d roles=%s "
                "images=%d image_base64_chars=%d tools=%d stream=%r "
                "generate_keys=%s detail=%r",
                model_name,
                features["message_count"],
                features["roles"],
                features["image_count"],
                features["image_base64_chars"],
                len(tools or []),
                getattr(self, "stream", None),
                sorted(generate_kwargs),
                _safe_error_text(error),
            )
            raise

    setattr(call_with_diagnostics, _PATCH_MARKER, True)
    ArkChatModel._call_api = call_with_diagnostics
