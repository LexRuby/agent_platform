import json
from types import SimpleNamespace

import fakeredis
import pytest

from app.publication_runtime import (
    capture_publication_model,
    materialize_publication_model,
)


class Storage:
    def __init__(self):
        self._client = fakeredis.FakeAsyncRedis(decode_responses=True)

    async def get_credential(self, user, credential_id):
        if credential_id != "owner-cred":
            return None
        return SimpleNamespace(data={"type": "ark_credential"})

    async def list_credentials(self, user):
        return [SimpleNamespace(
            id=f"cred-{user}-ark", created_at="2026-01-01T00:00:00",
            data={"type": "ark_credential"},
        ), SimpleNamespace(
            id=f"cred-{user}-openai", created_at="2026-01-01T00:00:00",
            data={"type": "openai"},
        )]


@pytest.mark.asyncio
async def test_capture_uses_source_agent_model_and_credential_type():
    storage = Storage()
    await storage._client.mset({
        "agentscope:user:alice:session:other": json.dumps({
            "agent_id": "other", "updated_at": "2026-02-02T00:00:00",
            "config": {"chat_model_config": {
                "type": "openai", "credential_id": "other-cred", "model": "wrong",
            }},
        }),
        "agentscope:user:alice:session:source": json.dumps({
            "agent_id": "source", "updated_at": "2026-01-01T00:00:00",
            "config": {"chat_model_config": {
                "type": "ark_credential", "credential_id": "owner-cred",
                "model": "doubao-fixed", "parameters": {"temperature": 0.1},
            }},
        }),
    })
    runtime = await capture_publication_model(storage, "alice", "source")
    assert runtime == {
        "type": "ark_credential", "credential_type": "ark_credential",
        "model": "doubao-fixed", "parameters": {"temperature": 0.1},
    }


@pytest.mark.asyncio
async def test_materialize_uses_callers_matching_credential_not_owners():
    storage = Storage()
    runtime = {
        "type": "ark_credential", "credential_type": "ark_credential",
        "model": "doubao-fixed", "parameters": {"temperature": 0.1},
    }
    config = await materialize_publication_model(storage, "bob", runtime)
    assert config["credential_id"] == "cred-bob-ark"
    assert config["model"] == "doubao-fixed"
    assert "owner-cred" not in json.dumps(config)


@pytest.mark.asyncio
async def test_materialize_requires_matching_credential_type():
    storage = Storage()
    runtime = {
        "type": "dashscope", "credential_type": "dashscope",
        "model": "qwen", "parameters": {},
    }
    with pytest.raises(ValueError, match="内部模型凭证"):
        await materialize_publication_model(storage, "bob", runtime)
