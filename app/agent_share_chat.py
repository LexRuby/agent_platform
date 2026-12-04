"""Agent Forge 发布物公开对话端点（cURL/SSE 直调）。

用户需求（2026-12-03）：agent 开发完点发布后，能得到一个 URL 的调用
方式——支持流式，返回信息与平台内对话一致：用了哪些工具、思考了
多久、消费了多少 token、最终返回（类似 Coze 发布后无缝迁移到其他
前端）。

与 MCP 端点（agent_share_mcp，run_task/get_run 轮询协议）互补：
- 本端点是**普通 HTTP/SSE**——任何前端/脚本 curl 一次即可接入；
- 事件帧与官方 ``GET /sessions/{sid}/stream`` 同构（TEXT_BLOCK_DELTA、
  TOOL_CALL_START/END、MODEL_CALL_END token 帧、REPLY_END...），
  前端迁移零学习成本；
- 附加 META（run 元信息）与 SUMMARY（工具/耗时/token 汇总）帧，
  一条流看完"用了什么工具、跑了多久、烧了多少 token"。

鉴权：Bearer 账户级 API Key（与 MCP 共用签发/吊销体系，AuthMiddleware
解析账号身份并记录 Key 摘要用于消费归因；发布物权限仍逐次校验）。

端点：
- ``POST /agent-share/chat/{published_id}``：发任务，返回 SSE 流
  body: ``{"task": "任务内容", "session_id": "可选复用会话"}``
- ``GET  /agent-share/chat/{published_id}/config``：cookie 登录后
  签发/查询 token，返回 URL + cURL 示例（发布页"复制调用"数据源）
"""

import asyncio
import json
import os
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse, StreamingResponse

from agentscope.app.message_bus import MessageBusKeys

from .agent_share_mcp import (
    IdempotencyConflictError,
    _RUN_KEY,
    _get_run,
    _publication,
    _run_task,
)
from .auth import (
    MCP_TOKEN_LAST_USED_KEY,
    MCP_TOKEN_USE_COUNT_KEY,
    _active_mcp_token_records,
    _audit_api_key,
    _mcp_token_hash,
    create_account_api_key,
    get_or_create_account_api_key,
    list_api_key_audit,
    require_cookie_user,
    revoke_account_api_key,
    update_account_api_key,
)

agent_share_chat_router = APIRouter(tags=["agent-share-chat"])

_HEARTBEAT_INTERVAL_SECS = 30
_RUN_DEADLINE_SECS = int(os.environ.get("AGENTFORGE_SHARE_RUN_TIMEOUT_SECS", "1800"))


def _frame(event: dict, event_id: str | None = None) -> str:
    prefix = f"id: {event_id}\n" if event_id else ""
    return f"{prefix}data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _parse_ts(value: Any) -> float | None:
    """ISO 时间字符串 → epoch 秒（无 tz 按 UTC；解析失败返回 None）。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError):
        return None


def _duration(started_at: Any, ended_at: Any) -> float | None:
    start = _parse_ts(started_at)
    end = _parse_ts(ended_at)
    if start is None or end is None:
        return None
    return round(max(end - start, 0.0), 3)


class _RunStats:
    """从事件流收集本次 run 的可观测汇总（工具/token/耗时）。"""

    def __init__(self) -> None:
        self.tools: list[str] = []
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_input_tokens = 0
        self.model_calls = 0
        self.model_call_stack: deque[float] = deque()
        self.model_duration = 0.0
        self.reply_started_at: Any = None
        self.reply_end_at: Any = None
        self.finished_reason: Any = None
        self.error: Any = None

    def observe(self, evt: dict) -> None:
        etype = evt.get("type")
        if etype == "REPLY_START":
            self.reply_started_at = evt.get("created_at")
        elif etype == "MODEL_CALL_START":
            ts = _parse_ts(evt.get("created_at"))
            if ts is not None:
                self.model_call_stack.append(ts)
        elif etype == "MODEL_CALL_END":
            self.input_tokens += int(evt.get("input_tokens") or 0)
            self.output_tokens += int(evt.get("output_tokens") or 0)
            self.cache_input_tokens += int(evt.get("cache_input_tokens") or 0)
            self.model_calls += 1
            if self.model_call_stack:
                start = self.model_call_stack.popleft()
                end = _parse_ts(evt.get("created_at"))
                if end is not None:
                    self.model_duration += max(end - start, 0.0)
        elif etype == "TOOL_CALL_START":
            self.tools.append(str(evt.get("tool_call_name") or "?"))
        elif etype == "REPLY_END":
            self.reply_end_at = evt.get("created_at")
            self.finished_reason = evt.get("finished_reason")
            self.error = evt.get("error")

    def summary(self, run: dict) -> dict:
        return {
            "type": "SUMMARY",
            "run_id": run.get("run_id"),
            "session_id": run.get("session_id"),
            "published_id": run.get("published_id"),
            "finished_reason": self.finished_reason,
            "error": self.error,
            "duration_secs": _duration(self.reply_started_at, self.reply_end_at),
            "model_duration_secs": round(self.model_duration, 3),
            "model_calls": self.model_calls,
            "tools": self.tools,
            "tool_calls": len(self.tools),
            "tokens": {
                "input": self.input_tokens,
                "output": self.output_tokens,
                "cache_input": self.cache_input_tokens,
            },
        }


class _EventSubscription:
    def __init__(
        self,
        since: str | None,
        queue: asyncio.Queue[dict | None],
        feeder_task: asyncio.Task[None],
    ) -> None:
        self.since = since
        self.queue = queue
        self.feeder_task = feeder_task


async def _open_event_subscription(
    message_bus: Any,
    session_id: str,
    *,
    cursor: str | None = None,
    latest: bool = True,
) -> _EventSubscription:
    """建立订阅；启动时取最新游标，恢复时从指定游标重放。"""
    event_key = MessageBusKeys.session_events(session_id)
    since = cursor
    if latest:
        previous = await message_bus.log_read(
            event_key,
            max_count=MessageBusKeys.SESSION_REPLAY_MAX_LEN,
        )
        since = str(previous[-1][0]) if previous else None
    ready = asyncio.Event()
    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def _feeder() -> None:
        try:
            async for event in message_bus.subscribe(
                event_key,
                on_ready=ready.set,
            ):
                await queue.put(event)
        except asyncio.CancelledError:
            pass
        finally:
            await queue.put(None)

    feeder_task = asyncio.create_task(
        _feeder(),
        name=f"share-chat-sse:{session_id}",
    )
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
    except BaseException:
        feeder_task.cancel()
        try:
            await feeder_task
        except asyncio.CancelledError:
            pass
        raise
    return _EventSubscription(since, queue, feeder_task)


async def _close_event_subscription(subscription: _EventSubscription) -> None:
    subscription.feeder_task.cancel()
    try:
        await subscription.feeder_task
    except asyncio.CancelledError:
        pass


async def _sse_events(
    message_bus: Any,
    run: dict,
    subscription: _EventSubscription | None = None,
) -> AsyncGenerator[str, None]:
    """一条 SSE 流 = META 帧 + 本轮官方事件流 + SUMMARY 帧。"""
    session_id = run["session_id"]
    stats = _RunStats()
    subscription = subscription or await _open_event_subscription(
        message_bus,
        session_id,
        cursor=run.get("event_cursor"),
        latest=False,
    )
    seen: set[str] = set()
    finished = False
    deadline = time.monotonic() + _RUN_DEADLINE_SECS

    try:
        yield _frame({
            "type": "META",
            "run_id": run.get("run_id"),
            "session_id": session_id,
            "published_id": run.get("published_id"),
        })

        for entry_id, event in await message_bus.log_read(
            MessageBusKeys.session_events(session_id),
            since=subscription.since,
            max_count=MessageBusKeys.SESSION_REPLAY_MAX_LEN,
        ):
            seen.add(str(entry_id))
            stats.observe(event)
            yield _frame(event, str(entry_id))
            if event.get("type") == "REPLY_END":
                finished = True
                break

        while not finished:
            try:
                item = await asyncio.wait_for(
                    subscription.queue.get(),
                    timeout=_HEARTBEAT_INTERVAL_SECS,
                )
            except asyncio.TimeoutError:
                if time.monotonic() > deadline:
                    stats.finished_reason = "timeout"
                    stats.error = f"运行超过 {_RUN_DEADLINE_SECS} 秒，任务可能仍在后台执行"
                    yield _frame({
                        "type": "RUN_TIMEOUT", "run_id": run.get("run_id"),
                        "error": stats.error, "retryable": True,
                    })
                    break
                yield ":\n\n"
                continue
            if item is None:
                stats.finished_reason = "interrupted"
                stats.error = "事件流中断，请使用 run_id 查询状态或从 Last-Event-ID 续传"
                yield _frame({
                    "type": "STREAM_INTERRUPTED", "run_id": run.get("run_id"),
                    "error": stats.error, "retryable": True,
                })
                break
            entry_id = item.get("_entry_id")
            if entry_id is not None:
                if str(entry_id) in seen:
                    continue
                seen.add(str(entry_id))
            event = {k: v for k, v in item.items() if k != "_entry_id"}
            stats.observe(event)
            yield _frame(event, str(entry_id) if entry_id is not None else None)
            if event.get("type") == "REPLY_END":
                break
    finally:
        await _close_event_subscription(subscription)

    yield _frame(stats.summary(run))


def _api_key_view(
    digest: str, record: dict, last_used_at: str = "", use_count: int = 0,
) -> dict:
    expires_at = record.get("expires_at")
    status = "active"
    if expires_at:
        try:
            expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                status = "expired"
        except ValueError:
            status = "expired"
    return {
        "id": digest,
        "name": record.get("name") or "默认 API Key",
        "description": record.get("description") or "",
        "created_at": record.get("created_at") or "",
        "expires_at": expires_at,
        "last_used_at": last_used_at or None,
        "use_count": use_count,
        "status": status,
    }


class ApiKeyCreateRequest(BaseModel):
    name: str = Field(default="默认 API Key", max_length=50)
    description: str = Field(default="", max_length=200)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class ApiKeyUpdateRequest(BaseModel):
    name: str = Field(default="默认 API Key", max_length=50)
    description: str = Field(default="", max_length=200)
    expires_at: str | None = None


@agent_share_chat_router.get("/agent-share/api-keys")
async def list_api_keys(request: Request) -> dict:
    caller = await require_cookie_user(request)
    records = await _active_mcp_token_records(caller)
    digests = list(records)
    redis = request.app.state.storage._client  # noqa: SLF001
    last_used = await redis.hmget(MCP_TOKEN_LAST_USED_KEY, digests) if digests else []
    use_counts = await redis.hmget(MCP_TOKEN_USE_COUNT_KEY, digests) if digests else []
    keys = [
        _api_key_view(
            digest, record, last_used[index] or "", int(use_counts[index] or 0),
        )
        for index, (digest, record) in enumerate(records.items())
    ]
    keys.sort(key=lambda item: item["created_at"], reverse=True)
    return {"keys": keys}


@agent_share_chat_router.post("/agent-share/api-keys")
async def create_api_key(
    request: Request, body: ApiKeyCreateRequest | None = None,
) -> Response:
    caller = await require_cookie_user(request)
    body = body or ApiKeyCreateRequest()
    expires_at = None
    if body.expires_in_days is not None:
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
        ).isoformat()
    token = await create_account_api_key(
        caller, body.name, body.description, expires_at,
    )
    digest = _mcp_token_hash(token)
    records = await _active_mcp_token_records(caller)
    return {
        **_api_key_view(digest, records[digest]),
        "token": token,
        "auth": f"Bearer {token}",
    }


@agent_share_chat_router.patch("/agent-share/api-keys/{digest}")
async def edit_api_key(
    digest: str, body: ApiKeyUpdateRequest, request: Request,
) -> Response:
    caller = await require_cookie_user(request)
    if body.expires_at:
        try:
            datetime.fromisoformat(body.expires_at.replace("Z", "+00:00"))
        except ValueError:
            return JSONResponse({"detail": "expires_at 必须是 ISO 时间"}, status_code=422)
    if not await update_account_api_key(
        caller, digest, body.name, body.description, body.expires_at,
    ):
        return JSONResponse({"detail": "API Key 不存在"}, status_code=404)
    return {"ok": True}


@agent_share_chat_router.get("/agent-share/api-keys/audit")
async def api_key_audit(request: Request) -> Response:
    caller = await require_cookie_user(request)
    return {"events": await list_api_key_audit(caller)}


@agent_share_chat_router.post("/agent-share/api-keys/{digest}/reveal")
async def reveal_api_key(digest: str, request: Request) -> Response:
    caller = await require_cookie_user(request)
    records = await _active_mcp_token_records(caller)
    record = records.get(digest)
    if record is None:
        return JSONResponse({"detail": "API Key 不存在"}, status_code=404)
    token = record.get("token")
    if not token:
        return JSONResponse(
            {"detail": "旧 API Key 无法读取，请重新生成"}, status_code=410,
        )
    await _audit_api_key(caller, digest, "revealed")
    return {"token": token, "auth": f"Bearer {token}"}


@agent_share_chat_router.delete("/agent-share/api-keys/{digest}")
async def revoke_api_key(digest: str, request: Request) -> Response:
    caller = await require_cookie_user(request)
    if not await revoke_account_api_key(caller, digest):
        return JSONResponse({"detail": "API Key 不存在"}, status_code=404)
    return {"ok": True}


@agent_share_chat_router.post("/agent-share/chat/{published_id}/v{version}")
@agent_share_chat_router.post("/agent-share/chat/{published_id}")
async def published_agent_chat(
    published_id: str, request: Request, version: int | None = None,
) -> Response:
    """发任务并返回 SSE 流（Bearer 账户级 API Key，AuthMiddleware 注入身份）。

    帧序列：``META`` → 官方事件帧（与平台内对话一致）→ ``SUMMARY``。
    """
    storage = request.app.state.storage
    caller = request.headers.get("x-user-id", "")
    publication = await _publication(storage, caller, published_id)
    if publication is None:
        return JSONResponse(
            {"detail": "发布物不存在或无权访问"}, status_code=404,
        )
    if version is not None and publication[0].get("source_version") != version:
        return JSONResponse({"detail": "发布物版本不匹配"}, status_code=404)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"detail": "JSON 解析失败"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"detail": "请求体必须是 JSON 对象"}, status_code=400)
    task = body.get("task")
    session_id = body.get("session_id")
    if not isinstance(task, str) or not task.strip():
        return JSONResponse({"detail": "task 必须是非空字符串"}, status_code=422)
    if session_id is not None and not isinstance(session_id, str):
        return JSONResponse({"detail": "session_id 必须是字符串"}, status_code=422)
    message_bus = request.app.state.message_bus
    subscription: _EventSubscription | None = None

    async def _before_start(run_session_id: str) -> str | None:
        nonlocal subscription
        subscription = await _open_event_subscription(
            message_bus,
            run_session_id,
        )
        return subscription.since

    try:
        run = await _run_task(
            storage, caller, published_id,
            {
                "task": task, "session_id": session_id or None,
                "idempotency_key": (
                    body.get("idempotency_key")
                    or request.headers.get("idempotency-key")
                ),
            },
            before_start=_before_start,
        )
    except BaseException as exc:
        if subscription is not None:
            await _close_event_subscription(subscription)
        if isinstance(exc, IdempotencyConflictError):
            return JSONResponse({"detail": str(exc)}, status_code=409)
        if isinstance(exc, ValueError):
            return JSONResponse({"detail": str(exc)}, status_code=400)
        raise

    if run.get("idempotent_replay") and subscription is not None:
        await _close_event_subscription(subscription)
        subscription = None
    return StreamingResponse(
        _sse_events(message_bus, run, subscription),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Run-ID": run["run_id"],
            "X-Session-ID": run["session_id"],
        },
    )


async def _load_http_run(
    storage: Any, caller: str, published_id: str, run_id: str,
) -> dict | None:
    raw = await storage._client.get(  # noqa: SLF001
        _RUN_KEY.format(user=caller, published_id=published_id, run_id=run_id),
    )
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


@agent_share_chat_router.get("/agent-share/chat/{published_id}/runs/{run_id}")
async def published_agent_run_status(
    published_id: str, run_id: str, request: Request,
) -> Response:
    storage = request.app.state.storage
    caller = request.headers.get("x-user-id", "")
    publication = await _publication(storage, caller, published_id)
    if publication is None:
        return JSONResponse({"detail": "发布物不存在或无权访问"}, status_code=404)
    try:
        result = await _get_run(
            storage, caller, published_id, {"run_id": run_id}, publication[0],
        )
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=404)
    return result


@agent_share_chat_router.get("/agent-share/chat/{published_id}/runs/{run_id}/stream")
async def published_agent_run_stream(
    published_id: str, run_id: str, request: Request,
) -> Response:
    storage = request.app.state.storage
    caller = request.headers.get("x-user-id", "")
    if await _publication(storage, caller, published_id) is None:
        return JSONResponse({"detail": "发布物不存在或无权访问"}, status_code=404)
    run = await _load_http_run(storage, caller, published_id, run_id)
    if run is None:
        return JSONResponse({"detail": "运行不存在或不属于当前账号"}, status_code=404)
    cursor = request.headers.get("last-event-id") or request.query_params.get("after")
    if cursor:
        run["event_cursor"] = cursor
    return StreamingResponse(
        _sse_events(request.app.state.message_bus, run),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
            "X-Run-ID": run_id, "X-Session-ID": run["session_id"],
        },
    )


@agent_share_chat_router.get("/agent-share/chat/{published_id}/config")
async def published_agent_chat_config(
    published_id: str,
    request: Request,
    issue: bool = True,
) -> Response:
    """返回直调示例；``issue=true`` 时复用或签发账户级 API Key。

    ``issue=false`` 仅供调用面板预览，不改动已有凭证。
    """
    caller = await require_cookie_user(request)
    publication = await _publication(
        request.app.state.storage, caller, published_id,
    )
    if publication is None:
        return JSONResponse(
            {"detail": "发布物不存在或无权访问"}, status_code=404,
        )
    source_version = publication[0].get("source_version")
    version_suffix = f"/v{source_version}" if source_version else ""
    endpoint = str(request.base_url).rstrip(
        "/",
    ) + f"/agent-share/chat/{published_id}{version_suffix}"
    token = (
        await get_or_create_account_api_key(caller)
        if issue
        else "<API_TOKEN>"
    )
    curl = (
        f'curl -N -X POST "{endpoint}" \\\n'
        f'  -H "Authorization: Bearer {token}" \\\n'
        f'  -H "Content-Type: application/json" \\\n'
        f'  -H "Idempotency-Key: request-001" \\\n'
        f"  -d '{json.dumps({'task': '你好，请介绍一下你自己'}, ensure_ascii=False)}'"
    )
    return {
        "endpoint": endpoint,
        "method": "POST",
        "version": source_version,
        "model": (publication[0].get("runtime_model") or {}).get("model") or "",
        "credential_policy": "模型与参数随发布版本固定；调用时使用当前账号同供应商的内部模型凭证",
        "issued": issue,
        "token": token,
        "auth": f"Bearer {token}",
        "curl": curl,
        "body": {
            "task": "string，必填：任务内容",
            "session_id": "string，可选：复用会话上下文续聊（META 帧返回）",
            "idempotency_key": "string，可选：24 小时内防止重复启动；也可用 Idempotency-Key 请求头",
        },
        "recovery": {
            "status": f"/agent-share/chat/{published_id}/runs/<RUN_ID>",
            "stream": f"/agent-share/chat/{published_id}/runs/<RUN_ID>/stream（支持 Last-Event-ID）",
        },
        "stream": (
            "SSE（text/event-stream）。帧与平台内对话事件同构："
            "TEXT_BLOCK_DELTA 文本增量、THINKING_BLOCK_DELTA 思考增量、"
            "TOOL_CALL_START/END 工具调用、MODEL_CALL_END token 消耗、"
            "REPLY_END 结束；附加 META（run 元信息）与 SUMMARY"
            "（工具列表/耗时/token 汇总）帧。"
        ),
    }
