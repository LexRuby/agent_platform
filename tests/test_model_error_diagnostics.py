import logging

import httpx
import openai
import pytest

from agentscope.message import Base64Source, DataBlock, Msg, TextBlock

from app import model_error_diagnostics as diagnostics


def test_summarize_request_counts_shapes_without_content():
    messages = [Msg(
        id="m1",
        role="user",
        name="user",
        content=[
            TextBlock(type="text", text="do not log this"),
            DataBlock(
                type="data",
                source=Base64Source(
                    type="base64",
                    media_type="image/png",
                    data="abcd",
                ),
            ),
            DataBlock(
                type="data",
                source=Base64Source(
                    type="base64",
                    media_type="application/pdf",
                    data="not-an-image",
                ),
            ),
        ],
    )]

    assert diagnostics.summarize_request(messages) == {
        "message_count": 1,
        "roles": {"user": 1},
        "image_count": 1,
        "image_base64_chars": 4,
    }


@pytest.mark.asyncio
async def test_bad_request_logs_safe_features_and_reraises(monkeypatch, caplog):
    from app.ark_credential import ArkChatModel

    response = httpx.Response(
        400,
        request=httpx.Request("POST", "https://ark.example/chat/completions"),
    )
    error = openai.BadRequestError(
        "InvalidParameter Request id: req-1 token=must-not-leak",
        response=response,
        body={"error": {"code": "InvalidParameter"}},
    )
    calls = []

    async def original(self, model_name, messages, tools=None, tool_choice=None, **kwargs):
        calls.append((model_name, messages, tools, tool_choice, kwargs))
        raise error

    monkeypatch.setattr(ArkChatModel, "_call_api", original)
    diagnostics.patch_ark_model_diagnostics()
    message = Msg(
        id="m1",
        role="user",
        name="user",
        content=[DataBlock(
            type="data",
            source=Base64Source(type="base64", media_type="image/png", data="abcdef"),
        )],
    )

    with caplog.at_level(logging.ERROR, logger="agentforge.model"):
        with pytest.raises(openai.BadRequestError) as caught:
            await ArkChatModel._call_api(
                object(),
                "kimi-test",
                [message],
                [{"type": "function"}],
                None,
                stream_options={"include_usage": True},
            )

    assert caught.value is error
    assert len(calls) == 1
    assert "kimi-test" in caplog.text
    assert "images=1" in caplog.text
    assert "image_base64_chars=6" in caplog.text
    assert "tools=1" in caplog.text
    assert "Request id: req-1" in caplog.text
    assert "must-not-leak" not in caplog.text
    assert "abcdef" not in caplog.text
