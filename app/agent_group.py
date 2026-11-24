"""小A 分组：动态、可持久化、按账号隔离的分组与排序叠加层。

与旧版"按名称硬编码推导分组"不同，本模块提供**完整的动态分组系统**：

- :class:`AgentGroupStore`：``data/agent_groups.json`` 按 ``{user: 分组结构}``
  持久化。结构为 ``{"groups": ["专利", "论文"], "members": {"专利": [id,...]}}``：
  ``groups`` 数组即组间顺序，``members[group]`` 数组即组内顺序；未出现在任何
  组的 agent 视为"未分组"，排在最后。
- 首次迁移：用户首次访问列表时，按历史名称映射把存量"专利/论文"智能体一次性
  种入分组（此后完全由用户手动管理，不再按名称推导）。
- :class:`AgentGroupMiddleware`：包在官方 app 内层，拦截
  ``GET /agent/`` / ``GET /agent/{id}``（注入 ``group`` + ``step`` 并排序）、
  ``DELETE /agent/{id}``（清理该 agent 的所有分组引用）。
- :mod:`agent_group_router`：分组 CRUD / 排序 / 组内移动 / agent 移动 的独立 API。

官方 ``AgentData`` 没有分组字段，本模块不改官方代码，仅叠加。
"""

import json
import logging
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .agent_type import _match, _read_body, _replay

_logger = logging.getLogger("agentforge.agent_group")

_BASE_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_FILE = _BASE_DIR / "data" / "agent_groups.json"

# 首次迁移的种子：历史安装脚本里的名称 → 分组与组内流水线顺序。
# 只在用户首次访问时写入一次，之后完全由用户手动管理。
SEED_GROUPS: dict[str, list[str]] = {
    "专利": [
        "专利说明书摘要智能体",
        "专利权利要求智能体",
        "专利发明内容智能体",
        "专利具体实施方式智能体",
        "专利背景技术智能体",
        "专利技术信息提取智能体",
        "专利技术方案分析智能体",
    ],
    "论文": [
        "论文标题与摘要智能体",
        "论文关键词智能体",
        "论文研究现状智能体",
        "论文科学问题智能体",
        "论文方法论智能体",
        "论文实验与结果智能体",
        "论文讨论智能体",
        "论文结论智能体",
    ],
}


class GroupNotFoundError(Exception):
    """目标分组不存在。"""


class GroupConflictError(Exception):
    """分组名冲突（已存在）。"""


def _groups_file() -> Path:
    return Path(
        os.environ.get("AGENTFORGE_AGENT_GROUPS_FILE", str(_DEFAULT_FILE)),
    )


def _name_of(agent: dict) -> str:
    data = agent.get("data") or {}
    return data.get("name") or agent.get("name") or ""


def _build_lookup(structure: dict) -> dict[str, tuple[str, int]]:
    """agent_id → (group, step)。step 从 1 起；未分组不在表中。"""
    lookup: dict[str, tuple[str, int]] = {}
    for group, ids in structure.get("members", {}).items():
        for i, aid in enumerate(ids, start=1):
            lookup[aid] = (group, i)
    return lookup


def _sort_key(agent: dict, lookup: dict[str, tuple[str, int]], groups: list[str]) -> tuple:
    """组顺序 → 组内 step → 名称 的稳定排序键；未分组排最后（按名称）。"""
    group, step = lookup.get(agent.get("id"), (None, 0))
    if group is None or group not in groups:
        group_idx = len(groups)
    else:
        group_idx = groups.index(group)
    return (group_idx, step if step else 9999, _name_of(agent))


def _tag(agent: dict, lookup: dict[str, tuple[str, int]]) -> None:
    group, step = lookup.get(agent.get("id"), (None, 0))
    agent["group"] = group
    agent["step"] = step


class AgentGroupStore:
    """user → 分组结构 的文件持久化。单 worker 部署下读写足够。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else _groups_file()

    def load(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except Exception as e:  # noqa: BLE001 - 损坏文件降级为空
            _logger.warning("agent 分组文件损坏（按空处理）%s: %s", self.path, e)
            return {}
        if not isinstance(data, dict):
            return {}
        return {
            user: self._normalize(rec)
            for user, rec in data.items()
            if isinstance(rec, dict)
        }

    @staticmethod
    def _normalize(rec: dict) -> dict:
        groups = [g for g in rec.get("groups", []) if isinstance(g, str)]
        members_raw = rec.get("members", {})
        members: dict[str, list[str]] = {}
        for g in groups:
            raw = members_raw.get(g, []) if isinstance(members_raw, dict) else []
            members[g] = [m for m in raw if isinstance(m, str)] if isinstance(raw, list) else []
        return {"groups": groups, "members": members}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8",
        )

    def get_user(self, user: str) -> dict:
        rec = self.load().get(user)
        if rec is None:
            return {"groups": [], "members": {}}
        return rec

    def _set_user(self, user: str, rec: dict) -> None:
        data = self.load()
        data[user] = self._normalize(rec)
        self._save(data)

    def is_seeded(self, user: str) -> bool:
        return user in self.load()

    def ensure_seeded(self, user: str, agents: list[dict]) -> None:
        """用户首次访问时按名称种入历史分组（幂等：已存在则跳过）。"""
        if self.is_seeded(user):
            return
        name_to_id: dict[str, str] = {}
        for a in agents:
            if isinstance(a, dict) and a.get("id") and _name_of(a):
                name_to_id[_name_of(a)] = a["id"]
        groups: list[str] = []
        members: dict[str, list[str]] = {}
        for group, names in SEED_GROUPS.items():
            ids = [name_to_id[n] for n in names if n in name_to_id]
            if ids:
                groups.append(group)
                members[group] = ids
        self._set_user(user, {"groups": groups, "members": members})

    def create_group(self, user: str, name: str) -> None:
        rec = self.get_user(user)
        if name in rec["groups"]:
            raise GroupConflictError(name)
        rec["groups"].append(name)
        rec["members"][name] = []
        self._set_user(user, rec)

    def rename_group(self, user: str, old: str, new: str) -> None:
        rec = self.get_user(user)
        if old not in rec["groups"]:
            raise GroupNotFoundError(old)
        if new != old and new in rec["groups"]:
            raise GroupConflictError(new)
        idx = rec["groups"].index(old)
        rec["groups"][idx] = new
        rec["members"][new] = rec["members"].pop(old, [])
        self._set_user(user, rec)

    def delete_group(self, user: str, name: str) -> None:
        rec = self.get_user(user)
        if name not in rec["groups"]:
            raise GroupNotFoundError(name)
        rec["groups"].remove(name)
        rec["members"].pop(name, None)
        self._set_user(user, rec)

    def set_order(self, user: str, groups: list[str]) -> None:
        rec = self.get_user(user)
        existing = set(rec["groups"])
        if len(groups) != len(existing) or set(groups) != existing:
            raise ValueError("groups 必须与现有分组一一对应")
        rec["groups"] = list(groups)
        self._set_user(user, rec)

    def set_members(self, user: str, group: str, agent_ids: list[str]) -> None:
        rec = self.get_user(user)
        if group not in rec["groups"]:
            raise GroupNotFoundError(group)
        rec["members"][group] = [
            a for a in dict.fromkeys(agent_ids) if isinstance(a, str)
        ]
        self._set_user(user, rec)

    def move_agent(self, user: str, agent_id: str, group: str | None) -> None:
        """把 agent 移到 group（追加到末尾）；group 为 None 则移出所有分组。"""
        rec = self.get_user(user)
        if group is not None and group not in rec["groups"]:
            raise GroupNotFoundError(group)
        for g in rec["members"]:
            rec["members"][g] = [x for x in rec["members"][g] if x != agent_id]
        if group is not None:
            rec["members"][group].append(agent_id)
        self._set_user(user, rec)

    def remove_agent(self, user: str, agent_id: str) -> None:
        rec = self.get_user(user)
        changed = False
        for g in rec["members"]:
            if agent_id in rec["members"][g]:
                rec["members"][g] = [x for x in rec["members"][g] if x != agent_id]
                changed = True
        if changed:
            self._set_user(user, rec)


def _default_store() -> AgentGroupStore:
    return AgentGroupStore()


class AgentGroupMiddleware:
    """在官方 agent API 上叠加分组：GET 注入排序，DELETE 清理引用。"""

    def __init__(self, app, store: AgentGroupStore | None = None) -> None:
        self.app = app
        self.store = store or _default_store()

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        method = scope.get("method", "")
        m = _match(path, method)
        if not m:
            await self.app(scope, receive, send)
            return
        agent_id = m["id"]
        user = self._user(scope)

        if method == "GET":
            await self._run_inject(scope, receive, send, user, is_list=agent_id is None)
            return
        if method == "DELETE" and agent_id is not None:
            await self._run_delete(scope, receive, send, user, agent_id)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _user(scope: dict) -> str:
        for k, v in scope.get("headers", []):
            if k.decode().lower() == "x-user-id":
                return v.decode()
        return ""

    async def _run_inject(self, scope, receive, send, user: str, is_list: bool) -> None:
        state = {"start": None, "chunks": []}

        async def send_wrapper(message) -> None:
            if message["type"] == "http.response.start":
                state["start"] = message
                return
            if message["type"] == "http.response.body":
                state["chunks"].append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = b"".join(state["chunks"])
                status = (state["start"] or {}).get("status", 500)
                if status == 200:
                    body = self._inject(body, user, is_list)
                await _replay(state, send, override_body=body)
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)

    def _inject(self, body: bytes, user: str, is_list: bool) -> bytes:
        try:
            data = json.loads(body)
        except Exception:  # noqa: BLE001
            return body
        if not isinstance(data, dict):
            return body

        if is_list and isinstance(data.get("agents"), list):
            agents = data["agents"]
            self.store.ensure_seeded(user, agents)
            structure = self.store.get_user(user)
            lookup = _build_lookup(structure)
            groups = structure["groups"]
            for a in agents:
                if isinstance(a, dict):
                    _tag(a, lookup)
            data["agents"].sort(key=lambda a: _sort_key(a, lookup, groups))
        elif not is_list and "id" in data:
            lookup = _build_lookup(self.store.get_user(user))
            _tag(data, lookup)
        else:
            return body
        try:
            return json.dumps(data, ensure_ascii=False).encode("utf-8")
        except Exception as e:  # noqa: BLE001
            _logger.warning("agent_group 注入失败: %s", e)
            return body

    async def _run_delete(self, scope, receive, send, user: str, agent_id: str) -> None:
        state = {"start": None, "chunks": []}

        async def send_wrapper(message) -> None:
            if message["type"] == "http.response.start":
                state["start"] = message
                return
            if message["type"] == "http.response.body":
                state["chunks"].append(message.get("body", b""))
                if message.get("more_body"):
                    return
                status = (state["start"] or {}).get("status", 500)
                if status in (200, 204):
                    self.store.remove_agent(user, agent_id)
                await _replay(state, send)
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)


# ── 分组 CRUD / 排序 / 移动 API ─────────────────────────────────────────

class GroupCreate(BaseModel):
    name: str


class GroupRename(BaseModel):
    name: str


class GroupOrder(BaseModel):
    groups: list[str]


class GroupMembers(BaseModel):
    agent_ids: list[str]


class AgentGroupAssign(BaseModel):
    group: str | None = None


class GroupState(BaseModel):
    groups: list[str] = []
    members: dict[str, list[str]] = {}


agent_group_router = APIRouter(tags=["agent-group"])


def _user_of(request: Request) -> str:
    return request.headers.get("X-User-ID", "") or request.headers.get("x-user-id", "")


def _state(store: AgentGroupStore, user: str) -> GroupState:
    rec = store.get_user(user)
    return GroupState(groups=rec["groups"], members=rec["members"])


@agent_group_router.get("/agent-groups", response_model=GroupState)
async def list_groups(request: Request) -> GroupState:
    return _state(_default_store(), _user_of(request))


@agent_group_router.post("/agent-groups", response_model=GroupState)
async def create_group(body: GroupCreate, request: Request) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="分组名不能为空")
    try:
        store.create_group(user, name)
    except GroupConflictError:
        raise HTTPException(status_code=409, detail=f"分组已存在: {name}")
    return _state(store, user)


@agent_group_router.patch("/agent-groups/{name}", response_model=GroupState)
async def rename_group(name: str, body: GroupRename, request: Request) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    new = body.name.strip()
    if not new:
        raise HTTPException(status_code=400, detail="分组名不能为空")
    try:
        store.rename_group(user, name, new)
    except GroupNotFoundError:
        raise HTTPException(status_code=404, detail=f"分组不存在: {name}")
    except GroupConflictError:
        raise HTTPException(status_code=409, detail=f"分组已存在: {new}")
    return _state(store, user)


@agent_group_router.delete("/agent-groups/{name}", response_model=GroupState)
async def delete_group(name: str, request: Request) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    try:
        store.delete_group(user, name)
    except GroupNotFoundError:
        raise HTTPException(status_code=404, detail=f"分组不存在: {name}")
    return _state(store, user)


@agent_group_router.put("/agent-groups/order", response_model=GroupState)
async def set_group_order(body: GroupOrder, request: Request) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    try:
        store.set_order(user, body.groups)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _state(store, user)


@agent_group_router.put("/agent-groups/{name}/members", response_model=GroupState)
async def set_group_members(
    name: str, body: GroupMembers, request: Request,
) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    try:
        store.set_members(user, name, body.agent_ids)
    except GroupNotFoundError:
        raise HTTPException(status_code=404, detail=f"分组不存在: {name}")
    return _state(store, user)


@agent_group_router.put("/agents/{agent_id}/group", response_model=GroupState)
async def assign_agent_group(
    agent_id: str, body: AgentGroupAssign, request: Request,
) -> GroupState:
    store = _default_store()
    user = _user_of(request)
    try:
        store.move_agent(user, agent_id, body.group)
    except GroupNotFoundError:
        raise HTTPException(status_code=404, detail=f"分组不存在: {body.group}")
    return _state(store, user)
