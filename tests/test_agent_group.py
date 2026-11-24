"""agent_group 模块测试：动态分组存储 / 中间件注入排序 / 分组 CRUD API。

测试隔离原则：
- 分组文件 → tmp_path（不读写 data/agent_groups.json）
- HTTP → starlette TestClient（ASGI 进程内调用，模拟官方 agent API）
- 响应结构取自 tests/official_contract.py（真实契约），禁止手写内联结构
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agent_group import (
    SEED_GROUPS,
    AgentGroupMiddleware,
    AgentGroupStore,
    GroupConflictError,
    GroupNotFoundError,
    agent_group_router,
)


@pytest.fixture
def store(tmp_path):
    return AgentGroupStore(tmp_path / "groups.json")


@pytest.fixture
def client(store):
    """模拟官方 agent API（列表/单个/删除），包上 AgentGroupMiddleware。"""
    from tests.official_contract import (
        agent_item,
        list_agent_response,
        post_agent_response,
    )

    inner = FastAPI()
    db = {"next": 1, "agents": {}}

    @inner.post("/agent/")
    async def create(body: dict):
        aid = f"a{db['next']}"
        db["next"] += 1
        db["agents"][aid] = body
        return post_agent_response(aid)

    @inner.get("/agent/")
    async def list_():
        return list_agent_response(
            [agent_item(k, v) for k, v in db["agents"].items()],
        )

    @inner.get("/agent/{aid}")
    async def get_one(aid: str):
        return agent_item(aid, db["agents"][aid])

    @inner.delete("/agent/{aid}")
    async def remove(aid: str):
        db["agents"].pop(aid, None)
        return {"ok": True}

    app = AgentGroupMiddleware(inner, store=store)
    return TestClient(app)


USER = {"X-User-ID": "wangnan"}


class TestStore:
    def test_default_empty(self, store):
        assert store.get_user("u") == {"groups": [], "members": {}}

    def test_create_group(self, store):
        store.create_group("u", "专利")
        assert store.get_user("u") == {"groups": ["专利"], "members": {"专利": []}}

    def test_create_group_conflict(self, store):
        store.create_group("u", "专利")
        with pytest.raises(GroupConflictError):
            store.create_group("u", "专利")

    def test_rename_group(self, store):
        store.create_group("u", "专利")
        store.move_agent("u", "a1", "专利")
        store.rename_group("u", "专利", "IP")
        assert store.get_user("u") == {"groups": ["IP"], "members": {"IP": ["a1"]}}

    def test_rename_group_conflict(self, store):
        store.create_group("u", "A")
        store.create_group("u", "B")
        with pytest.raises(GroupConflictError):
            store.rename_group("u", "A", "B")

    def test_rename_missing_raises(self, store):
        with pytest.raises(GroupNotFoundError):
            store.rename_group("u", "nope", "X")

    def test_delete_group(self, store):
        store.create_group("u", "专利")
        store.move_agent("u", "a1", "专利")
        store.delete_group("u", "专利")
        assert store.get_user("u") == {"groups": [], "members": {}}

    def test_set_order(self, store):
        store.create_group("u", "A")
        store.create_group("u", "B")
        store.set_order("u", ["B", "A"])
        assert store.get_user("u")["groups"] == ["B", "A"]

    def test_set_order_mismatch_raises(self, store):
        store.create_group("u", "A")
        store.create_group("u", "B")
        with pytest.raises(ValueError):
            store.set_order("u", ["A"])

    def test_set_members(self, store):
        store.create_group("u", "专利")
        store.set_members("u", "专利", ["a1", "a2", "a1"])
        assert store.get_user("u")["members"]["专利"] == ["a1", "a2"]

    def test_move_agent_between_groups(self, store):
        store.create_group("u", "A")
        store.create_group("u", "B")
        store.move_agent("u", "a1", "A")
        store.move_agent("u", "a1", "B")
        assert store.get_user("u")["members"] == {"A": [], "B": ["a1"]}

    def test_move_agent_ungroup(self, store):
        store.create_group("u", "A")
        store.move_agent("u", "a1", "A")
        store.move_agent("u", "a1", None)
        assert store.get_user("u")["members"] == {"A": []}

    def test_remove_agent(self, store):
        store.create_group("u", "A")
        store.move_agent("u", "a1", "A")
        store.remove_agent("u", "a1")
        assert store.get_user("u")["members"] == {"A": []}

    def test_seed_from_names(self, store):
        agents = [
            {"id": "a1", "data": {"name": "论文结论智能体"}},
            {"id": "a2", "data": {"name": "专利说明书摘要智能体"}},
            {"id": "a3", "data": {"name": "无关智能体"}},
        ]
        store.ensure_seeded("u", agents)
        rec = store.get_user("u")
        assert rec["groups"] == ["专利", "论文"]
        assert rec["members"]["专利"] == ["a2"]
        assert rec["members"]["论文"] == ["a1"]

    def test_seed_idempotent(self, store, tmp_path):
        agents = [{"id": "a1", "data": {"name": "论文结论智能体"}}]
        store.ensure_seeded("u", agents)
        mtime = (tmp_path / "groups.json").stat().st_mtime_ns
        store.ensure_seeded("u", agents)
        assert (tmp_path / "groups.json").stat().st_mtime_ns == mtime

    def test_corrupted_file_degrades(self, tmp_path):
        f = tmp_path / "groups.json"
        f.write_text("{not json", encoding="utf-8")
        assert AgentGroupStore(f).load() == {}


class TestMiddlewareRead:
    def _post(self, client, name):
        return client.post("/agent/", json={"name": name}).json()["agent_id"]

    def test_list_injects_group_step_and_sorts(self, client):
        self._post(client, "专利说明书摘要智能体")
        self._post(client, "专利权利要求智能体")
        self._post(client, "机械控制实验室 v3")
        agents = client.get("/agent/", headers=USER).json()["agents"]
        got = [(a["group"], a["step"], a["data"]["name"]) for a in agents]
        assert got == [
            ("专利", 1, "专利说明书摘要智能体"),
            ("专利", 2, "专利权利要求智能体"),
            (None, 0, "机械控制实验室 v3"),
        ]

    def test_ungrouped_sorted_last_by_name(self, client):
        self._post(client, "智能体B")
        self._post(client, "智能体A")
        agents = client.get("/agent/", headers=USER).json()["agents"]
        assert [a["data"]["name"] for a in agents] == ["智能体A", "智能体B"]
        assert all(a["group"] is None for a in agents)

    def test_seed_writes_store(self, client, store):
        self._post(client, "论文结论智能体")
        client.get("/agent/", headers=USER)
        assert store.get_user("wangnan")["groups"] == ["论文"]

    def test_single_get_injects(self, client, store):
        aid = self._post(client, "论文结论智能体")
        client.get("/agent/", headers=USER)  # 触发 seed
        one = client.get(f"/agent/{aid}", headers=USER).json()
        assert one["group"] == "论文"
        assert one["step"] == 1

    def test_delete_cleans_group_reference(self, client, store):
        aid = self._post(client, "论文结论智能体")
        client.get("/agent/", headers=USER)
        assert "论文" in store.get_user("wangnan")["members"]
        assert aid in store.get_user("wangnan")["members"]["论文"]
        client.delete(f"/agent/{aid}", headers=USER)
        assert aid not in store.get_user("wangnan")["members"]["论文"]

    def test_empty_list_ok(self, client):
        assert client.get("/agent/", headers=USER).json()["agents"] == []

    def test_non_agent_passthrough(self, client):
        assert client.get("/nonexistent", headers=USER).status_code == 404

    async def test_non_http_scope_passthrough(self, store):
        called = []

        async def inner(scope, receive, send):
            called.append(scope["type"])

        app = AgentGroupMiddleware(inner, store=store)

        async def receive():
            return {"type": "lifespan.startup"}

        async def send(message):
            pass

        await app({"type": "lifespan"}, receive, send)
        assert called == ["lifespan"]


class TestRouter:
    @pytest.fixture(autouse=True)
    def _isolation(self, tmp_path, monkeypatch):
        monkeypatch.setenv(
            "AGENTFORGE_AGENT_GROUPS_FILE", str(tmp_path / "groups.json"),
        )

    @pytest.fixture
    def app(self):
        a = FastAPI()
        a.include_router(agent_group_router)
        return a

    @pytest.fixture
    def client(self, app):
        return TestClient(app)

    def test_list_initial_empty(self, client):
        assert client.get("/agent-groups", headers=USER).json() == {
            "groups": [], "members": {},
        }

    def test_create_and_list(self, client):
        r = client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        assert r.status_code == 200
        assert r.json()["groups"] == ["专利"]

    def test_create_duplicate_409(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        r = client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        assert r.status_code == 409

    def test_create_empty_name_400(self, client):
        assert client.post("/agent-groups", json={"name": "  "}, headers=USER).status_code == 400

    def test_rename(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        r = client.patch("/agent-groups/专利", json={"name": "IP"}, headers=USER)
        assert r.json()["groups"] == ["IP"]

    def test_rename_missing_404(self, client):
        r = client.patch("/agent-groups/nope", json={"name": "X"}, headers=USER)
        assert r.status_code == 404

    def test_delete(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        r = client.delete("/agent-groups/专利", headers=USER)
        assert r.json()["groups"] == []

    def test_set_order(self, client):
        client.post("/agent-groups", json={"name": "A"}, headers=USER)
        client.post("/agent-groups", json={"name": "B"}, headers=USER)
        r = client.put("/agent-groups/order", json={"groups": ["B", "A"]}, headers=USER)
        assert r.json()["groups"] == ["B", "A"]

    def test_set_members(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        r = client.put(
            "/agent-groups/专利/members",
            json={"agent_ids": ["a1", "a2"]},
            headers=USER,
        )
        assert r.json()["members"]["专利"] == ["a1", "a2"]

    def test_assign_agent_to_group(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        r = client.put("/agents/a1/group", json={"group": "专利"}, headers=USER)
        assert r.json()["members"]["专利"] == ["a1"]

    def test_assign_agent_ungroup(self, client):
        client.post("/agent-groups", json={"name": "专利"}, headers=USER)
        client.put("/agents/a1/group", json={"group": "专利"}, headers=USER)
        r = client.put("/agents/a1/group", json={"group": None}, headers=USER)
        assert r.json()["members"]["专利"] == []

    def test_assign_missing_group_404(self, client):
        r = client.put("/agents/a1/group", json={"group": "nope"}, headers=USER)
        assert r.status_code == 404
