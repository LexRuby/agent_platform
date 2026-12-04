"""Token 用量计量与统计（2026-09-07 消费计量 v1；v2 产品维度）。

SaaS 前置能力：用户要知道"我这个账号的消耗情况——模型、大A/小A、
输入、输出"。

数据源：官方 ``Msg.usage``（input/output/cache tokens），消息经
``RedisStorage.upsert_message`` 落库（流式回复会多次 upsert 同 id：
首写 rpush usage 为空，后续 lset 更新出终值）。

计量管道（两层）：
1. **实时钩子**：patch ``upsert_message``，为每条消息保存最新用量快照；
   流式更新只累计差额，调用次数不重复。Redis ``WATCH/MULTI`` 事务同时
   更新总量、来源、交叉明细和快照，避免并发覆盖。
2. **存量回填**：``backfill_usage()`` 启动时扫全部会话消息；旧 seen 记录与
   新快照共同保证幂等。日期默认按 Asia/Shanghai 统计。

归因：
- **模型**：每次消息更新都读取会话当前 ``chat_model_config``，不使用
  永久内存缓存；官方 Msg 不含模型名，历史消息以会话当前模型近似。
- **大A/小A**：session.agent_id + Msg.name（assistant 消息自带
  agent 显示名，主理人与成员各自落库自己的会话）

产品维度（v2，2026-09-08）：平台产出的产品只有两种形态——
**大A及team**（大A本体 + 全体成员小A 的整体消耗）与**独立小A**
（自身消耗）。``products`` 聚合按 ``LeaderTeamStore`` 的当前团队
结构归属：member 的消耗并入其所属大A 的 team 产品，方便直接看
"调用一次任务的成本"。

查询：``GET /usage/summary?days=N``——总计 + 按日期 + 按 agent +
按模型 + 按产品（含模型拆分与 team 成员构成）+ 按调用来源（平台默认 /
各账户级 API Key）+ API Key × 智能体 × 模型交叉明细。存储键按 user_id
隔离（复用认证注入，天然多租户）。
Bearer 请求由 AuthMiddleware 将 Key 摘要写入 contextvars，实时计量只保存
摘要 ID；升级前历史用量无法反推 Key，在来源统计中归入平台默认项。
"""

import json
import logging
import os
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request

from app.agent_type import AgentTypeStore, LEADER
from app.leader_team import LeaderTeamStore

_logger = logging.getLogger("agentforge.usage")

usage_router = APIRouter(tags=["agentforge"])

_USAGE_KEY = "agentforge:usage:{user}"
_USAGE_SOURCE_KEY = "agentforge:usage-source:{user}"
_USAGE_DETAIL_KEY = "agentforge:usage-detail:{user}"
_USAGE_MESSAGES_KEY = "agentforge:usage:messages"
_SEEN_KEY = "agentforge:usage:seen"
USAGE_SOURCE_PLATFORM = "platform"
_USAGE_TZ = ZoneInfo(os.environ.get("AGENTFORGE_USAGE_TIMEZONE", "Asia/Shanghai"))
usage_source: ContextVar[str] = ContextVar(
    "agentforge_usage_source", default=USAGE_SOURCE_PLATFORM,
)


def _bucket_fields(snapshot: dict) -> tuple[tuple[str, str], ...]:
    date = snapshot["date"]
    agent_id = snapshot["agent_id"]
    model = snapshot["model"]
    source = snapshot["source"]
    return (
        (_USAGE_KEY, _field(date, agent_id, model)),
        (_USAGE_SOURCE_KEY, f"{date}|{source}"),
        (_USAGE_DETAIL_KEY, f"{date}|{source}|{agent_id}|{model}"),
    )


async def _apply_usage(
    client: Any,
    user_id: str,
    session_id: str,
    message_id: str,
    snapshot: dict,
) -> int:
    from redis.exceptions import WatchError

    snapshot_field = f"{user_id}:{session_id}:{message_id}"
    watched = (
        _USAGE_KEY.format(user=user_id),
        _USAGE_SOURCE_KEY.format(user=user_id),
        _USAGE_DETAIL_KEY.format(user=user_id),
        _USAGE_MESSAGES_KEY,
        _SEEN_KEY,
    )
    for _attempt in range(20):
        try:
            async with client.pipeline(transaction=True) as pipe:
                await pipe.watch(*watched)
                old_raw = await pipe.hget(_USAGE_MESSAGES_KEY, snapshot_field)
                old = json.loads(old_raw) if old_raw else None
                if old is None and await pipe.sismember(_SEEN_KEY, message_id):
                    await pipe.unwatch()
                    return 0

                operations = []
                if old is not None and all(
                    old.get(key) == snapshot.get(key)
                    for key in ("date", "agent_id", "model", "source")
                ):
                    delta = {
                        key: snapshot[key] - old.get(key, 0)
                        for key in ("in", "out", "cache")
                    }
                    if not any(delta.values()):
                        await pipe.unwatch()
                        return 0
                    for key_template, field in _bucket_fields(snapshot):
                        operations.append((
                            key_template.format(user=user_id), field,
                            delta, 0, snapshot["agent_name"],
                        ))
                else:
                    if old is not None:
                        for key_template, field in _bucket_fields(old):
                            operations.append((
                                key_template.format(user=user_id), field,
                                {key: -old.get(key, 0) for key in ("in", "out", "cache")},
                                -1, "",
                            ))
                    for key_template, field in _bucket_fields(snapshot):
                        operations.append((
                            key_template.format(user=user_id), field,
                            {key: snapshot[key] for key in ("in", "out", "cache")},
                            1, snapshot["agent_name"],
                        ))

                merged = {}
                for key, field, delta, calls, agent_name in operations:
                    identity = (key, field)
                    if identity not in merged:
                        merged[identity] = [delta.copy(), calls, agent_name]
                    else:
                        current = merged[identity]
                        for metric in ("in", "out", "cache"):
                            current[0][metric] += delta[metric]
                        current[1] += calls
                        if agent_name:
                            current[2] = agent_name
                operations = [
                    (key, field, delta, calls, agent_name)
                    for (key, field), (delta, calls, agent_name) in merged.items()
                ]

                updated = []
                for key, field, delta, calls, agent_name in operations:
                    raw = await pipe.hget(key, field)
                    current = json.loads(raw) if raw else {
                        "in": 0, "out": 0, "cache": 0, "calls": 0,
                    }
                    value = {
                        **current,
                        "in": current.get("in", 0) + delta["in"],
                        "out": current.get("out", 0) + delta["out"],
                        "cache": current.get("cache", 0) + delta["cache"],
                        "calls": current.get("calls", 0) + calls,
                    }
                    if agent_name:
                        value["agent_name"] = agent_name
                    updated.append((key, field, value))

                pipe.multi()
                for key, field, value in updated:
                    await pipe.hset(key, field, json.dumps(value, ensure_ascii=False))
                await pipe.hset(
                    _USAGE_MESSAGES_KEY, snapshot_field,
                    json.dumps(snapshot, ensure_ascii=False),
                )
                await pipe.sadd(_SEEN_KEY, message_id)
                await pipe.execute()
                return 1
        except WatchError:
            continue
    raise RuntimeError("usage metering contention did not settle")


async def load_team_structure(
    storage: Any, user_id: str,
) -> tuple[set[str], dict[str, str]]:
    """该用户账号的团队结构（Redis，运行时权威）。

    返回 ``(leader 集合, member→leader 映射)``。含 AgentCreate 动态
    创建与 AgentInvite 邀请的成员——LeaderTeamStore 文件只记录创建
    leader 时的预置名单，动态组队（如使用发布产品）的成员只有
    Redis team 记录里有。失败降级空（测试栈无该方法）。
    """
    leaders: set[str] = set()
    m2l: dict[str, str] = {}
    try:
        teams = await storage.list_teams(user_id)
    except Exception:  # noqa: BLE001 — 无团队环境
        return leaders, m2l
    for t in teams or []:
        lid = getattr(t, "leader_agent_id", None)
        if not lid:
            continue
        members = getattr(getattr(t, "data", None), "members", None) or []
        if not members:
            continue
        leaders.add(lid)
        for m in members:
            m_aid = (
                m.get("agent_id") if isinstance(m, dict)
                else getattr(m, "agent_id", None)
            )
            if m_aid:
                m2l.setdefault(m_aid, lid)
    return leaders, m2l


def _field(date: str, agent_id: str, model: str) -> str:
    return f"{date}|{agent_id}|{model}"


def _today() -> str:
    return datetime.now(_USAGE_TZ).strftime("%Y-%m-%d")


def _message_date(msg: Any) -> str:
    value = (
        getattr(msg, "finished_at", None)
        or getattr(msg, "created_at", None)
        or ""
    )
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(_USAGE_TZ).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return _today()


def _usage_snapshot(
    msg: Any, agent_id: str, model: str, source: str,
) -> dict:
    usage = getattr(msg, "usage", None)
    return {
        "date": _message_date(msg),
        "agent_id": agent_id,
        "model": model,
        "source": source,
        "agent_name": str(getattr(msg, "name", "") or agent_id[:8]),
        "in": int(getattr(usage, "input_tokens", 0) or 0),
        "out": int(getattr(usage, "output_tokens", 0) or 0),
        "cache": int(getattr(usage, "cache_input_tokens", 0) or 0),
    }


def patch_usage_metering(storage: Any) -> None:
    """挂实时计量钩子。storage 为官方 RedisStorage。

    存量数据由 ``backfill_usage`` 处理（agent_service_app 启动钩子）。
    """
    original = type(storage).upsert_message

    async def metered_upsert(self: Any, user_id: str, session_id: str, msg: Any) -> None:
        await original(self, user_id, session_id, msg)
        try:
            usage = getattr(msg, "usage", None)
            has_usage = any(
                getattr(usage, name, 0) or 0
                for name in ("input_tokens", "output_tokens", "cache_input_tokens")
            )
            msg_id = str(getattr(msg, "id", ""))
            if not has_usage or not msg_id:
                return
            agent_id, model = await _resolve_session(self, user_id, session_id)
            snapshot = _usage_snapshot(msg, agent_id, model, usage_source.get())
            await _apply_usage(
                self._client, user_id, session_id, msg_id, snapshot,
            )
        except Exception:  # noqa: BLE001 — 计量失败不影响消息落库
            _logger.exception("usage metering failed (session=%s)", session_id)

    async def _resolve_session(self: Any, user_id: str, session_id: str) -> tuple[str, str]:
        """每次读取当前会话配置，避免模型切换后仍归因到旧模型。"""
        agent_id, model = "unknown", "unknown"
        try:
            raw = await self._client.get(
                f"agentscope:user:{user_id}:session:{session_id}"
            )
            if raw:
                rec = json.loads(raw)
                agent_id = rec.get("agent_id") or "unknown"
                mcfg = (rec.get("config") or {}).get("chat_model_config") or {}
                model = mcfg.get("model") or "unknown"
        except Exception:  # noqa: BLE001
            _logger.exception("usage: 解析会话归属失败 session=%s", session_id)
        return agent_id, model

    type(storage).upsert_message = metered_upsert  # type: ignore[method-assign]
    _logger.info("已挂 usage 计量钩子（upsert_message）")


async def _scan_user_sessions(storage: Any) -> dict[str, list[str]]:
    """扫会话**记录键** → ``{user_id: [session_id, ...]}``。

    必须扫记录键而非 ``sessions`` 索引键：官方 ``upsert_session``
    每次都写记录键（``agentscope:user:{u}:session:{sid}``），而
    ``agent:{aid}:sessions`` 索引只在新建时写——只认索引会漏掉
    部分用户（tests/test_usage_metering.py 回归锁定）。
    排除 ``:messages`` 列表键与段数不符的键。
    """
    result: dict[str, list[str]] = {}
    cursor = 0
    while True:
        cursor, keys = await storage._client.scan(
            cursor=cursor, match="agentscope:user:*:session:*", count=100
        )
        for k in keys:
            if k.endswith(":messages"):
                continue
            parts = k.split(":")
            # agentscope:user:{u}:session:{sid} → 恰好 5 段
            if len(parts) == 5:
                result.setdefault(parts[2], []).append(parts[4])
        if cursor == 0:
            break
    return result


async def backfill_usage(storage: Any, user_ids: list[str] | None = None) -> int:
    """存量回填：扫全部会话消息，usage 进统计（幂等，靠 seen Set）。

    Returns:
        本次新计量的消息条数。
    """
    metered = 0
    # 显式 user_ids：只回填指定用户；缺省全量（扫记录键发现用户）
    all_sessions = await _scan_user_sessions(storage)
    if user_ids is None:
        user_sessions = all_sessions
    else:
        user_sessions = {u: all_sessions.get(u, []) for u in user_ids}
    for user_id, sids in user_sessions.items():
        for sid in sids:
            raw = await storage._client.get(
                f"agentscope:user:{user_id}:session:{sid}"
            )
            if not raw:
                continue
            rec = json.loads(raw)
            agent_id = rec.get("agent_id") or "unknown"
            mcfg = (rec.get("config") or {}).get("chat_model_config") or {}
            model = mcfg.get("model") or "unknown"
            msgs, _more = await storage.list_messages(user_id, sid, limit=10_000)
            for m in msgs:
                usage = getattr(m, "usage", None)
                has_usage = any(
                    getattr(usage, name, 0) or 0
                    for name in ("input_tokens", "output_tokens", "cache_input_tokens")
                )
                msg_id = str(getattr(m, "id", ""))
                if not has_usage or not msg_id:
                    continue
                snapshot = _usage_snapshot(
                    m, agent_id, model, USAGE_SOURCE_PLATFORM,
                )
                metered += await _apply_usage(
                    storage._client, user_id, sid, msg_id, snapshot,
                )
    if metered:
        _logger.info("usage 回填完成：新计量 %d 条", metered)
    return metered


@usage_router.get("/usage/summary")
async def usage_summary(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    """账号用量汇总：总计 + 按日期 + 按大A/小A + 按模型 + 按产品。

    产品维度（v2）：平台产品 = 大A及team（leader + 全体成员的整体
    消耗）或 独立小A。member 消耗并入所属大A 的 team 产品——直观看
    "调用一次任务的成本"（team 行含模型拆分 + 成员构成明细）。

    复用认证中间件注入的 X-User-ID（多租户隔离随主链路）。
    """
    storage = request.app.state.storage
    user_id = request.headers.get("X-User-ID", "")
    raw = await storage._client.hgetall(_USAGE_KEY.format(user=user_id)) or {}
    source_raw = await storage._client.hgetall(
        _USAGE_SOURCE_KEY.format(user=user_id),
    ) or {}
    detail_raw = await storage._client.hgetall(
        _USAGE_DETAIL_KEY.format(user=user_id),
    ) or {}

    from datetime import timedelta

    start = (datetime.now(_USAGE_TZ) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    # 产品归属映射：member → leader；leader 自成 team。
    # 双数据源（2026-09-09 修复动态成员归属）：
    # 1. Redis team 记录（运行时权威）：AgentCreate 动态创建 + AgentInvite
    #    邀请的成员——使用发布产品组队的消耗全在这里，此前缺这层
    #    导致动态成员被错算成"独立小A"、leader 本体与成员分裂成两个产品
    # 2. LeaderTeamStore 文件（预置名单）：创建 leader 时的成员名单，
    #    从未组队的预置成员也归入 leader
    redis_leaders, redis_m2l = await load_team_structure(storage, user_id)
    teams = LeaderTeamStore().load()
    member_to_leader: dict[str, str] = {**redis_m2l}
    for leader_id, member_ids in teams.items():
        for m in member_ids:
            # 一个 member 被多个团队引用时归第一个（v1 简化）
            member_to_leader.setdefault(m, leader_id)
    # team 主体：有预置名单的 leader ∪ Redis 在册团队 leader
    team_leaders = {lid for lid, ms in teams.items() if ms} | redis_leaders

    agent_types = AgentTypeStore().load()

    def _product_of(agent_id: str) -> tuple[str, str]:
        """agent_id → (产品类型, 产品主体 id)。team=大A及团队，agent=独立。"""
        if agent_id in team_leaders:
            return "team", agent_id
        leader = member_to_leader.get(agent_id)
        if leader:
            return "team", leader
        return "agent", agent_id

    totals = {"in": 0, "out": 0, "cache": 0, "calls": 0}
    by_date: dict[str, dict] = {}
    by_agent: dict[str, dict] = {}
    by_model: dict[str, dict] = {}
    # 产品聚合：product_id → 总量；嵌套 by_model / 成员构成（team 专有）
    products: dict[str, dict] = {}

    def _bump(bucket: dict, val: dict) -> None:
        bucket["in"] += val["in"]
        bucket["out"] += val["out"]
        bucket["calls"] += val["calls"]

    for field, val_json in raw.items():
        date, agent_id, model = field.split("|", 2)
        val = json.loads(val_json)
        if date < start:
            continue
        totals["in"] += val["in"]
        totals["out"] += val["out"]
        totals["cache"] += val["cache"]
        totals["calls"] += val["calls"]

        d = by_date.setdefault(date, {"in": 0, "out": 0, "calls": 0})
        d["in"] += val["in"]
        d["out"] += val["out"]
        d["calls"] += val["calls"]

        a = by_agent.setdefault(
            agent_id,
            {"agent_id": agent_id, "name": val.get("agent_name", agent_id[:8]),
             "in": 0, "out": 0, "calls": 0},
        )
        _bump(a, val)

        m = by_model.setdefault(model, {"model": model, "in": 0, "out": 0, "calls": 0})
        _bump(m, val)

        # 产品维度
        ptype, pid = _product_of(agent_id)
        p = products.setdefault(
            pid,
            {
                "type": ptype,
                "product_id": pid,
                "name": "",
                "agent_type": agent_types.get(pid, "member"),
                "in": 0, "out": 0, "cache": 0, "calls": 0,
                "by_model": {},
                "members": {},
            },
        )
        _bump(p, val)
        p["cache"] += val["cache"]
        pm = p["by_model"].setdefault(model, {"model": model, "in": 0, "out": 0, "calls": 0})
        _bump(pm, val)
        mem = p["members"].setdefault(
            agent_id,
            {"agent_id": agent_id, "name": val.get("agent_name", agent_id[:8]),
             "in": 0, "out": 0, "calls": 0},
        )
        _bump(mem, val)

    by_source: dict[str, dict] = {
        USAGE_SOURCE_PLATFORM: {
            "source": USAGE_SOURCE_PLATFORM, "api_key_id": None,
            "in": 0, "out": 0, "cache": 0, "calls": 0,
        },
    }
    for field, val_json in source_raw.items():
        date, source = field.split("|", 1)
        if date < start:
            continue
        val = json.loads(val_json)
        bucket = by_source.setdefault(
            source,
            {
                "source": "api_key", "api_key_id": source,
                "in": 0, "out": 0, "cache": 0, "calls": 0,
            },
        )
        for metric in ("in", "out", "cache", "calls"):
            bucket[metric] += val[metric]

    # 升级前的历史记录没有来源明细，差额统一归入平台默认项。
    for metric in ("in", "out", "cache", "calls"):
        accounted = sum(item[metric] for item in by_source.values())
        by_source[USAGE_SOURCE_PLATFORM][metric] += max(
            totals[metric] - accounted, 0,
        )

    key_names: dict[str, str] = {}
    key_index = f"agentforge:mcp-token-user:{user_id}"
    for digest in await storage._client.smembers(key_index):
        raw_key = await storage._client.get(f"agentforge:mcp-token:{digest}")
        try:
            record = json.loads(raw_key) if raw_key else {}
        except (TypeError, ValueError):
            continue
        if record.get("user") == user_id and record.get("name"):
            key_names[digest] = str(record["name"])
    for source, bucket in by_source.items():
        if source != USAGE_SOURCE_PLATFORM:
            bucket["api_key_name"] = key_names.get(source) or None

    breakdown_by_key: dict[tuple[str, str, str], dict] = {}
    for field, val_json in detail_raw.items():
        date, source, agent_id, model = field.split("|", 3)
        if date < start:
            continue
        val = json.loads(val_json)
        group = (source, agent_id, model)
        item = breakdown_by_key.setdefault(group, {
            "source": USAGE_SOURCE_PLATFORM if source == USAGE_SOURCE_PLATFORM else "api_key",
            "api_key_id": None if source == USAGE_SOURCE_PLATFORM else source,
            "api_key_name": key_names.get(source) if source != USAGE_SOURCE_PLATFORM else None,
            "agent_id": agent_id,
            "agent_name": val.get("agent_name") or agent_id[:8],
            "model": model,
            "in": 0, "out": 0, "cache": 0, "calls": 0,
        })
        for metric in ("in", "out", "cache", "calls"):
            item[metric] += val[metric]

    # 产品名：team 用大A 名字（优先用量数据，其次 agent 存储）
    for pid, p in products.items():
        if p["type"] == "team":
            leader_val = p["members"].get(pid)
            p["name"] = leader_val["name"] if leader_val else f"团队({pid[:8]})"
        else:
            p["name"] = next(iter(p["members"].values()))["name"]

    products_out = []
    for p in products.values():
        entry = {
            "type": p["type"],
            "product_id": p["product_id"],
            "name": p["name"],
            "agent_type": p["agent_type"],
            "in": p["in"], "out": p["out"], "cache": p["cache"], "calls": p["calls"],
            "by_model": sorted(
                p["by_model"].values(), key=lambda x: -(x["in"] + x["out"]),
            ),
        }
        if p["type"] == "team":
            entry["members"] = sorted(
                p["members"].values(), key=lambda x: -(x["in"] + x["out"]),
            )
        products_out.append(entry)

    return {
        "days": days,
        "totals": totals,
        "by_date": [
            {"date": k, **v} for k, v in sorted(by_date.items(), reverse=True)
        ],
        "by_agent": sorted(by_agent.values(), key=lambda x: -(x["in"] + x["out"])),
        "by_model": sorted(by_model.values(), key=lambda x: -(x["in"] + x["out"])),
        "by_source": sorted(
            by_source.values(),
            key=lambda x: (x["source"] != USAGE_SOURCE_PLATFORM, -(x["in"] + x["out"])),
        ),
        "products": sorted(products_out, key=lambda x: -(x["in"] + x["out"])),
        "breakdown": sorted(
            breakdown_by_key.values(),
            key=lambda x: -(x["in"] + x["out"]),
        ),
    }
