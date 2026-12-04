"""Agent Forge 发布物公开对话直调（cURL/SSE）端点测试。

覆盖：账户级 API Key 鉴权、发布物可见性、SSE 帧序列（META → 官方事件
→ SUMMARY）、token/工具/耗时汇总的正确性。
"""

import asyncio
import json

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentscope.app._bus_ops import publish_session_event
from agentscope.app.message_bus import InMemoryMessageBus, MessageBusKeys

from app import auth as auth_mod
from app.agent_share_chat import (
    _RunStats,
    _open_event_subscription,
    _sse_events,
    agent_share_chat_router,
)
from app.auth import AuthMiddleware, auth_router
from tests.test_agent_share import _make_agent


class ChatStorage:
    def __init__(self):
        self._client = fakeredis.FakeAsyncRedis(decode_responses=True)
        self.agents = {("alice", "pub1"): _make_agent("alice", "pub1", "产品")}

    async def get_agent(self, user, agent_id):
        return self.agents.get((user, agent_id))


def _json_frame(frame):
    line = next(line for line in frame.splitlines() if line.startswith("data: "))
    return json.loads(line[6:])


class FakeBus:
    def __init__(self, events=None, replay=None):
        self.events = events or []
        self.replay = replay or []

    async def log_read(self, key, max_count=100, since=None):
        entries = self.replay
        if since is not None:
            since_seq = int(since.split("-")[0])
            entries = [
                (entry_id, event)
                for entry_id, event in entries
                if int(entry_id.split("-")[0]) > since_seq
            ]
        return entries[:max_count]

    async def subscribe(self, key, on_ready=None):
        if on_ready is not None:
            on_ready()
        for event in self.events:
            yield event


@pytest.fixture
def chat_env(tmp_path, monkeypatch):
    users = tmp_path / "users"
    users.mkdir()
    for user in ("alice", "bob", "carol"):
        (users / f"{user}.txt").write_text("pw", encoding="utf-8")
    monkeypatch.setattr(auth_mod, "USERS_DIR", users)
    storage = ChatStorage()
    asyncio.run(storage._client.set(
        "agentforge:share:pubmeta:pub1",
        json.dumps({
            "source_agent_id": "source", "source_version": 2,
            "team_mode": "blueprint", "display_name": "产品",
        }),
    ))
    monkeypatch.setattr(auth_mod, "_pool", storage._client)
    app = FastAPI()
    app.state.storage = storage
    app.state.message_bus = FakeBus()
    app.include_router(auth_router)
    app.include_router(agent_share_chat_router)
    client = TestClient(AuthMiddleware(app))
    return storage, client, app, monkeypatch


def _share(storage, mode="public", users=None):
    asyncio.run(storage._client.set(
        "agentforge:share:agent:pub1",
        json.dumps({"owner": "alice", "mode": mode, "users": users or []}),
    ))


def _bearer(client, user, published="pub1"):
    """登录并复用或签发账户级 API Key，返回 Authorization 头。"""
    client.post("/auth/login", json={"username": user, "password": "pw"})
    resp = client.get(f"/agent-share/chat/{published}/config")
    return {"Authorization": resp.json()["auth"]}


def _issue_token(user):
    """直接为 user 签发账户级 API Key（模拟曾有权后撤销）。"""
    return {"Authorization": "Bearer " + asyncio.run(
        auth_mod.create_account_api_key(user),
    )}


class TestRunStats:
    def test_summary_aggregates_tools_tokens_and_duration(self):
        stats = _RunStats()
        for event in [
            {"type": "REPLY_START", "created_at": "2026-12-04T00:00:00+00:00"},
            {"type": "MODEL_CALL_START", "created_at": "2026-12-04T00:00:00+00:00"},
            {"type": "TOOL_CALL_START", "tool_call_name": "search"},
            {"type": "MODEL_CALL_END", "created_at": "2026-12-04T00:00:02+00:00",
             "input_tokens": 100, "output_tokens": 50, "cache_input_tokens": 10},
            {"type": "REPLY_END", "created_at": "2026-12-04T00:00:05+00:00",
             "finished_reason": "stop"},
        ]:
            stats.observe(event)
        summary = stats.summary({"run_id": "r1", "session_id": "s1", "published_id": "pub1"})
        assert summary["type"] == "SUMMARY"
        assert summary["finished_reason"] == "stop"
        assert summary["duration_secs"] == 5.0
        assert summary["model_duration_secs"] == 2.0
        assert summary["model_calls"] == 1
        assert summary["tools"] == ["search"]
        assert summary["tool_calls"] == 1
        assert summary["tokens"] == {"input": 100, "output": 50, "cache_input": 10}


class TestSSEEvents:
    def test_stream_emits_meta_events_and_summary(self):
        run = {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}
        bus = FakeBus([
            {"type": "REPLY_START", "created_at": "2026-12-04T00:00:00+00:00"},
            {"type": "TEXT_BLOCK_DELTA", "delta": "你好"},
            {"type": "REPLY_END", "created_at": "2026-12-04T00:00:01+00:00",
             "finished_reason": "stop"},
        ])
        frames = [
            _json_frame(f)
            for f in asyncio.run(_collect(bus, run))
        ]
        assert frames[0]["type"] == "META"
        assert frames[0]["run_id"] == "r1"
        assert [f["type"] for f in frames] == [
            "META", "REPLY_START", "TEXT_BLOCK_DELTA", "REPLY_END", "SUMMARY",
        ]
        assert frames[-1]["type"] == "SUMMARY"
        assert frames[-1]["tokens"]["input"] == 0  # 无 MODEL_CALL_END 则默认 0

    def test_closing_after_meta_cancels_subscription(self):
        run = {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}
        assert asyncio.run(_close_after_meta(FakeBus(), run))

    def test_reused_session_skips_events_before_subscription_cursor(self):
        old_events = [
            ("1-0", {"type": "REPLY_START", "reply_id": "old"}),
            ("2-0", {"type": "MODEL_CALL_END", "input_tokens": 100,
                     "output_tokens": 50, "cache_input_tokens": 10}),
            ("3-0", {"type": "REPLY_END", "reply_id": "old"}),
        ]
        bus = FakeBus(
            replay=old_events,
            events=[
                {"type": "REPLY_START", "reply_id": "new"},
                {"type": "MODEL_CALL_END", "input_tokens": 4,
                 "output_tokens": 2, "cache_input_tokens": 0},
                {"type": "REPLY_END", "reply_id": "new"},
            ],
        )
        run = {
            "run_id": "r2", "session_id": "s1", "published_id": "pub1",
            "event_cursor": "3-0",
        }
        frames = [
            _json_frame(frame)
            for frame in asyncio.run(_collect(bus, run))
        ]
        assert [frame["type"] for frame in frames] == [
            "META", "REPLY_START", "MODEL_CALL_END", "REPLY_END", "SUMMARY",
        ]
        assert frames[1]["reply_id"] == "new"
        assert frames[-1]["tokens"] == {"input": 4, "output": 2, "cache_input": 0}

    def test_replay_and_live_overlap_is_emitted_once(self):
        current_events = [
            {"type": "REPLY_START", "reply_id": "new"},
            {"type": "TEXT_BLOCK_DELTA", "delta": "你好"},
            {"type": "REPLY_END", "reply_id": "new"},
        ]
        bus = FakeBus(events=[
            {**event, "_entry_id": f"{index}-0"}
            for index, event in enumerate(current_events, start=4)
        ])
        run = {"run_id": "r2", "session_id": "s1", "published_id": "pub1"}
        frames = [
            _json_frame(frame)
            for frame in asyncio.run(_collect_with_replay(bus, run, current_events))
        ]
        assert [frame["type"] for frame in frames] == [
            "META", "REPLY_START", "TEXT_BLOCK_DELTA", "REPLY_END", "SUMMARY",
        ]
        assert all("_entry_id" not in frame for frame in frames)


async def _close_after_meta(bus, run):
    subscription = await _open_event_subscription(bus, run["session_id"])
    stream = _sse_events(bus, run, subscription)
    await anext(stream)
    await stream.aclose()
    return subscription.feeder_task.done()


async def _collect_with_replay(bus, run, events):
    subscription = await _open_event_subscription(bus, run["session_id"])
    bus.replay = [
        (f"{index}-0", event)
        for index, event in enumerate(events, start=4)
    ]
    return [
        frame
        async for frame in _sse_events(bus, run, subscription)
    ]


async def _collect(bus, run):
    out = []
    async for frame in _sse_events(bus, run):
        out.append(frame)
    return out


class TestChatConfig:
    def test_config_requires_login_and_access(self, chat_env):
        storage, client, _, _ = chat_env
        _share(storage, "users", ["bob"])
        assert client.get("/agent-share/chat/pub1/config").status_code == 401
        client.post("/auth/login", json={"username": "carol", "password": "pw"})
        assert client.get("/agent-share/chat/pub1/config").status_code == 404

    def test_config_returns_endpoint_token_and_curl(self, chat_env):
        storage, client, _, _ = chat_env
        _share(storage, "users", ["bob"])
        client.post("/auth/login", json={"username": "bob", "password": "pw"})
        resp = client.get("/agent-share/chat/pub1/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["endpoint"].endswith("/agent-share/chat/pub1/v2")
        assert data["version"] == 2
        assert data["auth"].startswith("Bearer af_mcp_")
        assert "curl -N -X POST" in data["curl"]
        assert "Authorization: Bearer" in data["curl"]
        assert data["method"] == "POST"
        assert data["body"]["task"]
        assert data["issued"] is True

    def test_config_preview_does_not_issue_or_rotate_token(self, chat_env):
        storage, client, _, _ = chat_env
        _share(storage, "users", ["bob"])
        client.post("/auth/login", json={"username": "bob", "password": "pw"})
        preview = client.get("/agent-share/chat/pub1/config?issue=false")
        assert preview.status_code == 200
        assert preview.json()["issued"] is False
        assert preview.json()["token"] == "<API_TOKEN>"
        assert client.get("/auth/mcp-tokens/status").json()["active_count"] == 0

        issued = client.get("/agent-share/chat/pub1/config").json()
        client.get("/agent-share/chat/pub1/config?issue=false")
        assert client.get("/auth/mcp-tokens/status").json()["active_count"] == 1
        headers = {"Authorization": issued["auth"]}
        assert client.post(
            "/agent-share/chat/pub1", json={"task": "你好"}, headers=headers,
        ).status_code != 401
    def test_account_api_keys_list_create_and_revoke(self, chat_env):
        _, client, _, _ = chat_env
        client.post("/auth/login", json={"username": "bob", "password": "pw"})
        assert client.get("/agent-share/api-keys").json() == {"keys": []}

        created = client.post("/agent-share/api-keys")
        assert created.status_code == 200
        key = created.json()
        assert {"id", "created_at", "token", "auth", "name", "status"} <= set(key)
        assert key["token"].startswith("af_mcp_")
        assert key["name"] == "默认 API Key"

        listed = client.get("/agent-share/api-keys").json()["keys"]
        assert len(listed) == 1
        assert listed[0]["id"] == key["id"]
        assert listed[0]["created_at"] == key["created_at"]
        assert "token" not in listed[0]
        revealed = client.post(f"/agent-share/api-keys/{key['id']}/reveal")
        assert revealed.status_code == 200
        assert revealed.json()["token"] == key["token"]
        assert client.delete(f"/agent-share/api-keys/{'0' * 64}").status_code == 404
        assert client.delete(f"/agent-share/api-keys/{key['id']}").json() == {"ok": True}
        assert client.get("/agent-share/api-keys").json() == {"keys": []}
        assert client.post(
            "/agent-share/chat/pub1/v2",
            json={"task": "你好"},
            headers={"Authorization": key["auth"]},
        ).status_code == 401

    def test_one_account_key_calls_multiple_products_and_keys_coexist(self, chat_env):
        storage, client, _, _ = chat_env
        storage.agents[("alice", "pub2")] = _make_agent("alice", "pub2", "产品二")
        asyncio.run(storage._client.set(
            "agentforge:share:pubmeta:pub2",
            json.dumps({"source_agent_id": "source2", "source_version": 1}),
        ))
        for published in ("pub1", "pub2"):
            asyncio.run(storage._client.set(
                f"agentforge:share:agent:{published}",
                json.dumps({"owner": "alice", "mode": "users", "users": ["bob"]}),
            ))
        client.post("/auth/login", json={"username": "bob", "password": "pw"})
        first = client.post("/agent-share/api-keys").json()
        second = client.post("/agent-share/api-keys").json()
        assert first["id"] != second["id"]
        assert client.get("/auth/mcp-tokens/status").json()["active_count"] == 2

        for published, version in (("pub1", 2), ("pub2", 1)):
            for key in (first, second):
                assert client.post(
                    f"/agent-share/chat/{published}/v{version}",
                    json={"task": " "},
                    headers={"Authorization": key["auth"]},
                ).status_code == 422

    def test_legacy_product_bound_record_becomes_account_level(self, chat_env):
        storage, client, _, _ = chat_env
        storage.agents[("alice", "pub2")] = _make_agent("alice", "pub2", "产品二")
        asyncio.run(storage._client.mset({
            "agentforge:share:pubmeta:pub2": json.dumps({"source_version": 1}),
            "agentforge:share:agent:pub2": json.dumps(
                {"owner": "alice", "mode": "users", "users": ["bob"]},
            ),
        }))
        _share(storage, "users", ["bob"])
        token = asyncio.run(auth_mod.create_account_api_key("bob"))
        digest = auth_mod._mcp_token_hash(token)
        record_key = auth_mod.MCP_TOKEN_PREFIX + digest
        record = json.loads(asyncio.run(storage._client.get(record_key)))
        record["published_id"] = "pub1"
        asyncio.run(storage._client.set(record_key, json.dumps(record)))
        assert client.post(
            "/agent-share/chat/pub2/v1",
            json={"task": " "},
            headers={"Authorization": f"Bearer {token}"},
        ).status_code == 422
    def test_deleting_product_does_not_revoke_account_key(self, chat_env):
        from app.agent_share import cleanup_deleted_agent_share

        storage, _, _, _ = chat_env
        token = asyncio.run(auth_mod.create_account_api_key("bob"))
        asyncio.run(cleanup_deleted_agent_share(storage._client, "pub1", "alice"))
        assert asyncio.run(auth_mod.resolve_account_api_key(token)) == "bob"


class TestChatStream:
    def _run_stub(self, monkeypatch, run):
        async def fake_run_task(
            storage, caller, published_id, args, *, before_start=None,
        ):
            assert args["task"] == "你好"
            if before_start is not None:
                await before_start(run["session_id"])
            return run
        monkeypatch.setattr("app.agent_share_chat._run_task", fake_run_task)

    def test_requires_bearer(self, chat_env):
        storage, client, _, _ = chat_env
        _share(storage)
        assert client.post(
            "/agent-share/chat/pub1", json={"task": "你好"},
        ).status_code == 401

    def test_requires_access(self, chat_env):
        storage, client, _, monkeypatch = chat_env
        # carol 曾有权并持有 token，但当前可见性已撤销 → 404
        _share(storage, "users", ["bob"])
        self._run_stub(monkeypatch, {
            "run_id": "r1", "session_id": "s1", "published_id": "pub1",
        })
        headers = _issue_token("carol")
        assert client.post(
            "/agent-share/chat/pub1", json={"task": "你好"}, headers=headers,
        ).status_code == 404

    def test_valid_bearer_streams_frames(self, chat_env):
        storage, client, app, monkeypatch = chat_env
        _share(storage, "users", ["bob"])
        run = {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}
        self._run_stub(monkeypatch, run)
        bus = FakeBus([
            {"type": "REPLY_START", "created_at": "2026-12-04T00:00:00+00:00"},
            {"type": "MODEL_CALL_START", "created_at": "2026-12-04T00:00:00+00:00"},
            {"type": "MODEL_CALL_END", "created_at": "2026-12-04T00:00:02+00:00",
             "input_tokens": 12, "output_tokens": 3, "cache_input_tokens": 0},
            {"type": "TOOL_CALL_START", "tool_call_name": "search"},
            {"type": "TEXT_BLOCK_DELTA", "delta": "你好"},
            {"type": "REPLY_END", "created_at": "2026-12-04T00:00:05+00:00",
             "finished_reason": "stop"},
        ])
        app.state.message_bus = bus
        headers = _bearer(client, "bob")
        resp = client.post(
            "/agent-share/chat/pub1", json={"task": "你好"}, headers=headers,
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        frames = [_json_frame(f) for f in resp.text.split("\n\n") if "data: " in f]
        assert [f["type"] for f in frames] == [
            "META", "REPLY_START", "MODEL_CALL_START", "MODEL_CALL_END",
            "TOOL_CALL_START", "TEXT_BLOCK_DELTA", "REPLY_END", "SUMMARY",
        ]
        assert frames[-1]["tokens"] == {"input": 12, "output": 3, "cache_input": 0}
        assert frames[-1]["tools"] == ["search"]

    def test_api_key_digest_reaches_usage_context(self, chat_env):
        from app.usage_metering import usage_source

        storage, client, app, monkeypatch = chat_env
        _share(storage, "users", ["bob"])
        observed = []

        async def fake_run_task(
            storage, caller, published_id, args, *, before_start=None,
        ):
            observed.append(usage_source.get())
            await before_start("s1")
            return {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}

        monkeypatch.setattr("app.agent_share_chat._run_task", fake_run_task)
        app.state.message_bus = FakeBus()
        headers = _bearer(client, "bob")
        response = client.post(
            "/agent-share/chat/pub1/v2", json={"task": "你好"}, headers=headers,
        )
        assert response.status_code == 200
        token = headers["Authorization"].removeprefix("Bearer ")
        assert observed == [auth_mod._mcp_token_hash(token)]

    def test_versioned_url_checks_version_and_keeps_legacy_url(self, chat_env):
        storage, client, app, monkeypatch = chat_env
        _share(storage, "users", ["bob"])
        run = {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}
        self._run_stub(monkeypatch, run)
        app.state.message_bus = FakeBus()
        headers = _bearer(client, "bob")
        assert client.post(
            "/agent-share/chat/pub1/v2", json={"task": "你好"}, headers=headers,
        ).status_code == 200
        assert client.post(
            "/agent-share/chat/pub1/v1", json={"task": "你好"}, headers=headers,
        ).status_code == 404
        assert client.post(
            "/agent-share/chat/pub1", json={"task": "你好"}, headers=headers,
        ).status_code == 200

    def test_fast_run_is_captured_after_replay_log_cleanup(
        self, chat_env, monkeypatch,
    ):
        storage, client, app, _ = chat_env
        _share(storage)
        bus = InMemoryMessageBus()
        app.state.message_bus = bus
        run = {"run_id": "r1", "session_id": "s1", "published_id": "pub1"}

        async def fake_run_task(
            storage, caller, published_id, args, *, before_start=None,
        ):
            await before_start("s1")
            for event in [
                {"type": "REPLY_START", "reply_id": "reply-1"},
                {"type": "TEXT_BLOCK_DELTA", "delta": "快速回复"},
                {"type": "REPLY_END", "reply_id": "reply-1"},
            ]:
                await publish_session_event(bus, "s1", event)
            await bus.log_trim(MessageBusKeys.session_events("s1"))
            return run

        monkeypatch.setattr("app.agent_share_chat._run_task", fake_run_task)
        headers = _bearer(client, "bob")
        resp = client.post(
            "/agent-share/chat/pub1", json={"task": "你好"}, headers=headers,
        )
        assert resp.status_code == 200
        frames = [
            _json_frame(frame)
            for frame in resp.text.split("\n\n")
            if "data: " in frame
        ]
        assert [frame["type"] for frame in frames] == [
            "META", "REPLY_START", "TEXT_BLOCK_DELTA", "REPLY_END", "SUMMARY",
        ]
        assert frames[2]["delta"] == "快速回复"

    def test_rejects_empty_task(self, chat_env):
        storage, client, _, _ = chat_env
        _share(storage, "users", ["bob"])
        headers = _bearer(client, "bob")
        assert client.post(
            "/agent-share/chat/pub1", json={"task": "   "}, headers=headers,
        ).status_code == 422


class TestInvocationReliability:
    def test_named_key_expiry_usage_and_audit(self, chat_env):
        storage, client, _, _ = chat_env
        client.post("/auth/login", json={"username": "bob", "password": "pw"})
        created = client.post("/agent-share/api-keys", json={
            "name": "官网后端", "description": "生产环境", "expires_in_days": 30,
        })
        assert created.status_code == 200
        key = created.json()
        assert key["name"] == "官网后端"
        assert key["description"] == "生产环境"
        assert key["expires_at"]
        assert asyncio.run(auth_mod.resolve_account_api_key(key["token"])) == "bob"
        listed = client.get("/agent-share/api-keys").json()["keys"][0]
        assert listed["use_count"] == 1
        assert listed["last_used_at"]
        actions = [
            event["action"]
            for event in client.get("/agent-share/api-keys/audit").json()["events"]
        ]
        assert "created" in actions

        record_key = auth_mod.MCP_TOKEN_PREFIX + key["id"]
        record = json.loads(asyncio.run(storage._client.get(record_key)))
        record["expires_at"] = "2000-01-01T00:00:00+00:00"
        asyncio.run(storage._client.set(record_key, json.dumps(record)))
        assert asyncio.run(auth_mod.resolve_account_api_key(key["token"])) is None
        replacement = asyncio.run(auth_mod.get_or_create_account_api_key("bob"))
        assert replacement != key["token"]

    def test_rate_limit_returns_429(self, chat_env, monkeypatch):
        storage, client, _, _ = chat_env
        _share(storage)
        monkeypatch.setattr(auth_mod, "API_KEY_RATE_LIMIT", 1)
        headers = _issue_token("bob")
        first = client.post(
            "/agent-share/chat/pub1/v2", json={"task": " "}, headers=headers,
        )
        second = client.post(
            "/agent-share/chat/pub1/v2", json={"task": " "}, headers=headers,
        )
        assert first.status_code == 422
        assert second.status_code == 429
        assert second.headers["retry-after"] == "60"

    def test_resume_stream_replays_after_cursor(self, chat_env):
        storage, client, app, _ = chat_env
        _share(storage)
        run = {
            "run_id": "r-resume", "session_id": "s-resume", "published_id": "pub1",
            "event_cursor": None,
        }
        asyncio.run(storage._client.set(
            "agentforge:share:mcp-run:bob:pub1:r-resume", json.dumps(run),
        ))
        app.state.message_bus = FakeBus(replay=[
            ("1-0", {"type": "REPLY_START"}),
            ("2-0", {"type": "TEXT_BLOCK_DELTA", "delta": "前半"}),
            ("3-0", {"type": "TEXT_BLOCK_DELTA", "delta": "后半"}),
            ("4-0", {"type": "REPLY_END"}),
        ])
        response = client.get(
            "/agent-share/chat/pub1/runs/r-resume/stream",
            headers={**_issue_token("bob"), "Last-Event-ID": "2-0"},
        )
        assert response.status_code == 200
        frames = [
            _json_frame(frame) for frame in response.text.split("\n\n")
            if "data: " in frame
        ]
        assert [frame.get("delta") for frame in frames if frame["type"] == "TEXT_BLOCK_DELTA"] == ["后半"]

    def test_timeout_has_explicit_event_and_summary(self, monkeypatch):
        class SilentBus(FakeBus):
            async def subscribe(self, key, on_ready=None):
                if on_ready is not None:
                    on_ready()
                await asyncio.Future()
                yield {}

        monkeypatch.setattr("app.agent_share_chat._RUN_DEADLINE_SECS", 0)
        monkeypatch.setattr("app.agent_share_chat._HEARTBEAT_INTERVAL_SECS", 0.001)
        run = {"run_id": "slow", "session_id": "s1", "published_id": "pub1"}
        frames = [
            _json_frame(frame) for frame in asyncio.run(_collect(SilentBus(), run))
            if "data: " in frame
        ]
        assert [frame["type"] for frame in frames] == ["META", "RUN_TIMEOUT", "SUMMARY"]
        assert frames[-1]["finished_reason"] == "timeout"
        assert frames[-1]["error"]
