import json

import pytest

from agentscope.message import Base64Source, DataBlock, Msg, TextBlock
from agentscope.model import ChatResponse
from agentscope.model._model_usage import ChatUsage

from app import model_call_metrics as metrics
from app.chat_safety import _RUN_IDENTITY


def test_request_metrics_counts_shape_without_content():
    messages = [Msg(
        id="m1",
        role="user",
        name="user",
        content=[
            TextBlock(type="text", text="secret text"),
            DataBlock(
                type="data",
                source=Base64Source(type="base64", media_type="image/png", data="abcd"),
            ),
        ],
    )]

    result = metrics.request_metrics(messages, [{"type": "function", "function": {"name": "Read"}}])

    assert result["message_count"] == 1
    assert result["roles"] == {"user": 1}
    assert result["text_chars"] == len("secret text")
    assert result["image_count"] == 1
    assert result["image_base64_chars"] == 4
    assert result["tool_count"] == 1
    assert result["tool_names"] == ["Read"]
    assert result["tool_schema_bytes"] > 0


@pytest.mark.asyncio
async def test_streamed_call_logs_usage_and_never_logs_content(monkeypatch, capsys):
    from app.ark_credential import ArkChatModel

    async def original(self, model_name, messages, tools=None, tool_choice=None, **kwargs):
        async def stream():
            yield ChatResponse(content=[], is_last=False)
            yield ChatResponse(
                content=[],
                is_last=True,
                usage=ChatUsage(input_tokens=100, output_tokens=20, time=1, cache_input_tokens=80),
            )
        return stream()

    monkeypatch.setattr(ArkChatModel, "_call_api", original)
    metrics.patch_ark_call_metrics()
    messages = [Msg(
        id="m1", role="user", name="user",
        content=[TextBlock(type="text", text="do not log this")],
    )]

    identity_token = _RUN_IDENTITY.set(("session-1", "agent-1"))
    try:
        stream = await ArkChatModel._call_api(object(), "kimi-test", messages, [])
        assert stream is not None
        chunks = [chunk async for chunk in stream]
    finally:
        _RUN_IDENTITY.reset(identity_token)

    assert len(chunks) == 2
    output = capsys.readouterr().out
    record = next(
        json.loads(line.removeprefix("model_call "))
        for line in output.splitlines()
        if line.startswith("model_call ")
    )
    assert record["model"] == "kimi-test"
    assert record["session_id"] == "session-1"
    assert record["agent_id"] == "agent-1"
    assert record["status"] == "completed"
    assert record["usage"] == {
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_input_tokens": 80,
    }
    assert "do not log this" not in output
