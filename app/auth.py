"""用户管理：文件驱动的登录/登出 + Redis 会话 + ASGI 鉴权中间件。

设计：
- 用户来源：不开放注册。服务器上的用户文件夹（AGENTFORGE_USERS_DIR，默认
  ``data/users/``）里每个 ``<用户名>.txt`` 文件即一个账号，文件内容为明文密码
  （首尾空白忽略）。增删用户/改密码 = 增删改文件，下次登录生效。
- 会话：随机 token 存 Redis ``agentforge:sess:<token>`` → username，TTL 7 天（滑动续期）
- 鉴权：ASGI 中间件校验 cookie ``agentforge_session``，通过后把身份重写进
  ``X-User-ID`` 请求头——客户端伪造的 X-User-ID 无效；未登录时业务 API 返回
  401，页面入口 302 跳转 /login
- 官方 Web UI 前端零改动：同源部署浏览器自动携带 cookie
"""

import base64
import binascii
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path

import redis.asyncio as aioredis
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from .usage_metering import USAGE_SOURCE_PLATFORM, usage_source

REDIS_HOST = os.environ.get("AGENTFORGE_REDIS_HOST", "localhost")
REDIS_PORT = int(os.environ.get("AGENTFORGE_REDIS_PORT", "6379"))
USERS_DIR = Path(os.environ.get("AGENTFORGE_USERS_DIR", "data/users"))

SESSION_COOKIE = "agentforge_session"
SESSION_TTL = 7 * 24 * 3600
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_-]{2,32}$")

SESS_PREFIX = "agentforge:sess:"
MCP_TOKEN_PREFIX = "agentforge:mcp-token:"
MCP_TOKEN_USER_PREFIX = "agentforge:mcp-token-user:"
MCP_TOKEN_VALUE_PREFIX = "af_mcp_"
MCP_TOKEN_AUDIT_PREFIX = "agentforge:mcp-token-audit:"
MCP_TOKEN_LAST_USED_KEY = "agentforge:mcp-token-last-used"
MCP_TOKEN_USE_COUNT_KEY = "agentforge:mcp-token-use-count"
MCP_TOKEN_RATE_PREFIX = "agentforge:mcp-token-rate:"
API_KEY_RATE_LIMIT = int(os.environ.get("AGENTFORGE_API_KEY_RATE_LIMIT", "120"))

# 放行规则：认证端点、登录页与静态资源（未登录可访问）
STATIC_EXACT = {"/login", "/health", "/agentforge.svg", "/favicon.ico"}
STATIC_PREFIX = ("/assets/",)

_pool: aioredis.Redis | None = None
_login_hooks: list[Callable[[str], Awaitable[None]]] = []


def register_login_hook(hook: Callable[[str], Awaitable[None]]) -> None:
    """Register non-blocking account refresh work triggered after login."""
    if hook not in _login_hooks:
        _login_hooks.append(hook)


async def _run_login_hooks(username: str) -> None:
    for hook in tuple(_login_hooks):
        try:
            await hook(username)
        except Exception:  # noqa: BLE001 - refresh must never break login
            logging.getLogger("agentforge.auth").exception(
                "登录后刷新任务失败: %s",
                username,
            )


def _redis() -> aioredis.Redis:
    global _pool
    if _pool is None:
        _pool = aioredis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)
    return _pool


def _check_password(username: str, password: str) -> bool:
    """对照用户文件夹里的明文密码文件校验。"""
    if not USERNAME_RE.match(username):
        return False
    pw_file = USERS_DIR / f"{username}.txt"
    try:
        stored = pw_file.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return bool(stored) and secrets.compare_digest(
        password.encode(), stored.encode(),
    )


async def _new_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    await _redis().set(SESS_PREFIX + token, username, ex=SESSION_TTL)
    return token


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token,
        max_age=SESSION_TTL, httponly=True, samesite="lax", path="/",
    )


class AuthBody(BaseModel):
    username: str
    password: str


auth_router = APIRouter(prefix="/auth", tags=["auth"])


@auth_router.post("/login", summary="登录（用户由服务器 users 文件夹维护，无注册）")
async def login(body: AuthBody, response: Response) -> dict:
    if not _check_password(body.username, body.password):
        raise HTTPException(401, "用户名或密码错误")
    token = await _new_session(body.username)
    _set_session_cookie(response, token)
    if _login_hooks:
        asyncio.create_task(_run_login_hooks(body.username))
    return {"username": body.username}


@auth_router.post("/logout", summary="登出")
async def logout(response: Response) -> dict:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


async def require_cookie_user(request: Request) -> str:
    """仅接受 Cookie session；供所有凭证管理/签发端点复用。"""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "未登录")
    username = await _redis().get(SESS_PREFIX + token)
    if username is None:
        raise HTTPException(401, "未登录或会话已过期")
    await _redis().expire(SESS_PREFIX + token, SESSION_TTL)
    return username


@auth_router.get("/me", summary="当前登录用户（未登录返回 401）")
async def me(request: Request) -> dict:
    return {"username": await require_cookie_user(request)}


@auth_router.get("/mcp-tokens/status", summary="当前账号 MCP 凭证状态")
async def mcp_tokens_status(request: Request) -> dict:
    username = await require_cookie_user(request)
    active = await _active_mcp_token_records(username)
    return {"active_count": len(active)}


@auth_router.delete("/mcp-tokens", summary="吊销当前账号全部 MCP 凭证")
async def revoke_mcp_tokens(request: Request) -> dict:
    username = await require_cookie_user(request)
    redis = _redis()
    index_key = MCP_TOKEN_USER_PREFIX + username
    hashes = await redis.smembers(index_key)
    if hashes:
        await redis.delete(*(MCP_TOKEN_PREFIX + item for item in hashes))
    await redis.delete(index_key)
    return {"ok": True, "revoked_count": len(hashes)}


def _mcp_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _api_key_record_expired(record: dict) -> bool:
    expires_at = record.get("expires_at")
    if not expires_at:
        return False
    try:
        expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except ValueError:
        return True
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry <= datetime.now(timezone.utc)


async def _active_mcp_token_records(username: str) -> dict[str, dict]:
    """读取用户 token 索引，同时清理丢失、损坏或串账号的记录。"""
    redis = _redis()
    index_key = MCP_TOKEN_USER_PREFIX + username
    records: dict[str, dict] = {}
    invalid: list[str] = []
    for digest in await redis.smembers(index_key):
        raw = await redis.get(MCP_TOKEN_PREFIX + digest)
        try:
            record = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            record = None
        if not isinstance(record, dict) or record.get("user") != username:
            invalid.append(digest)
            continue
        records[digest] = record
    if invalid:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.srem(index_key, *invalid)
            for digest in invalid:
                pipe.delete(MCP_TOKEN_PREFIX + digest)
            await pipe.execute()
    return records


async def _audit_api_key(username: str, digest: str, action: str) -> None:
    entry = {
        "action": action, "key_id": digest,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    key = MCP_TOKEN_AUDIT_PREFIX + username
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.lpush(key, json.dumps(entry, ensure_ascii=False))
        pipe.ltrim(key, 0, 199)
        await pipe.execute()


async def list_api_key_audit(username: str, limit: int = 50) -> list[dict]:
    rows = await _redis().lrange(MCP_TOKEN_AUDIT_PREFIX + username, 0, limit - 1)
    result = []
    for raw in rows:
        try:
            result.append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    return result


async def create_account_api_key(
    username: str,
    name: str = "",
    description: str = "",
    expires_at: str | None = None,
) -> str:
    """签发账户级 API Key；同一账号可同时保留多个有效 Key。"""
    token = MCP_TOKEN_VALUE_PREFIX + secrets.token_urlsafe(32)
    digest = _mcp_token_hash(token)
    record = {
        "user": username,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "name": name.strip()[:50] or "默认 API Key",
        "description": description.strip()[:200],
        "expires_at": expires_at,
        "token": token,
    }
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.set(MCP_TOKEN_PREFIX + digest, json.dumps(record))
        pipe.sadd(MCP_TOKEN_USER_PREFIX + username, digest)
        await pipe.execute()
    await _audit_api_key(username, digest, "created")
    return token


async def get_or_create_account_api_key(username: str) -> str:
    """复用可读取的账户级 Key；没有可用 Key 时才签发。"""
    records = await _active_mcp_token_records(username)
    readable = [
        record for record in records.values()
        if isinstance(record.get("token"), str) and record["token"]
        and not _api_key_record_expired(record)
    ]
    if readable:
        readable.sort(key=lambda record: record.get("created_at") or "", reverse=True)
        return readable[0]["token"]
    return await create_account_api_key(username)


async def revoke_account_api_key(username: str, digest: str) -> bool:
    """吊销当前账号的单个 API Key；不得跨账号删除。"""
    redis = _redis()
    key = MCP_TOKEN_PREFIX + digest
    raw = await redis.get(key)
    try:
        record = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        record = None
    if not isinstance(record, dict) or record.get("user") != username:
        return False
    async with redis.pipeline(transaction=True) as pipe:
        pipe.delete(key)
        pipe.srem(MCP_TOKEN_USER_PREFIX + username, digest)
        await pipe.execute()
    await _audit_api_key(username, digest, "revoked")
    return True


async def update_account_api_key(
    username: str, digest: str, name: str, description: str,
    expires_at: str | None,
) -> bool:
    redis = _redis()
    key = MCP_TOKEN_PREFIX + digest
    raw = await redis.get(key)
    try:
        record = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        record = None
    if not isinstance(record, dict) or record.get("user") != username:
        return False
    record.update({
        "name": name.strip()[:50] or "默认 API Key",
        "description": description.strip()[:200],
        "expires_at": expires_at,
    })
    await redis.set(key, json.dumps(record, ensure_ascii=False))
    await _audit_api_key(username, digest, "updated")
    return True


async def resolve_account_api_key(token: str) -> str | None:
    """解析账户身份；目标发布物权限由业务端点单独校验。"""
    if not token.startswith(MCP_TOKEN_VALUE_PREFIX):
        return None
    raw = await _redis().get(MCP_TOKEN_PREFIX + _mcp_token_hash(token))
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    if _api_key_record_expired(record):
        return None
    digest = _mcp_token_hash(token)
    now = datetime.now(timezone.utc).isoformat()
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.hset(MCP_TOKEN_LAST_USED_KEY, digest, now)
        pipe.hincrby(MCP_TOKEN_USE_COUNT_KEY, digest, 1)
        await pipe.execute()
    return record.get("user") or None


class ApiKeyRateLimitExceeded(Exception):
    pass


async def check_account_api_key_rate_limit(digest: str) -> None:
    if API_KEY_RATE_LIMIT <= 0:
        return
    window = int(datetime.now(timezone.utc).timestamp() // 60)
    key = f"{MCP_TOKEN_RATE_PREFIX}{digest}:{window}"
    async with _redis().pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, 120, nx=True)
        count, _ = await pipe.execute()
    if count > API_KEY_RATE_LIMIT:
        raise ApiKeyRateLimitExceeded


_LOGIN_HTML = (Path(__file__).parent / "login.html").read_text(encoding="utf-8")


class AuthMiddleware:
    """ASGI 鉴权中间件：cookie 会话校验 + 身份注入。

    放行：/auth/*、GET 静态资源（/login、/assets/*、图标等）。
    拦截：其余一切业务请求——未登录 API 返回 401、页面入口 302 /login；
    已登录则把会话身份写入 X-User-ID 后放行（覆盖客户端可能伪造的值）。
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        method = scope["method"]

        if path.startswith("/auth/"):
            await self.app(scope, receive, send)
            return
        if method == "GET" and (
            path in STATIC_EXACT or path.startswith(STATIC_PREFIX)
        ):
            await self.app(scope, receive, send)
            return

        mcp_parts = path.split("/")
        is_mcp_protocol = (
            len(mcp_parts) == 5 and mcp_parts[1:3] == ["agent-share", "mcp"]
            and bool(mcp_parts[3]) and not mcp_parts[4]
        ) or (
            len(mcp_parts) == 4 and mcp_parts[1:3] == ["agent-share", "mcp"]
            and bool(mcp_parts[3])
        )
        # 发布物直调端点（含可选 /vN 版本路径）同 MCP 走账户级
        # Bearer API Key；/config 子路径仍走 cookie。
        is_chat_api = (
            len(mcp_parts) >= 4 and mcp_parts[1:3] == ["agent-share", "chat"]
            and bool(mcp_parts[3]) and mcp_parts[-1] != "config"
        )
        allow_bearer = is_mcp_protocol or is_chat_api
        try:
            username, source = await self._session_user(
                scope, allow_mcp=allow_bearer,
            )
        except ApiKeyRateLimitExceeded:
            await _send_rate_limited(send)
            return
        if username is None:
            # 浏览器导航（GET + Accept: text/html）一律 307 → /login：
            # 只跳 / 的话，未登录直接打开/刷新 /chat、/mcp 等深链接会看到
            # 裸 401 JSON（2026-09-04 E2E 发现）。API 客户端仍收 401 JSON。
            accept = next(
                (
                    v.decode("latin-1")
                    for k, v in scope.get("headers", [])
                    if k == b"accept"
                ),
                "",
            )
            if method == "GET" and "text/html" in accept:
                await _send_redirect(send, "/login")
            else:
                await _send_unauthorized(send)
            return

        # 身份以服务端会话为准，覆盖任何客户端提供的 X-User-ID
        headers = [
            (k, v) for k, v in scope["headers"] if k != b"x-user-id"
        ]
        headers.append((b"x-user-id", username.encode()))
        scope["headers"] = headers
        source_token = usage_source.set(source)
        try:
            await self.app(scope, receive, send)
        finally:
            usage_source.reset(source_token)

    async def _session_user(
        self, scope, *, allow_mcp: bool = False,
    ) -> tuple[str | None, str]:
        if allow_mcp:
            for key, value in scope.get("headers", []):
                if key != b"authorization":
                    continue
                scheme, _, credential = value.decode("latin-1").partition(" ")
                if scheme.lower() == "bearer" and credential:
                    username = await resolve_account_api_key(credential)
                    source = (
                        _mcp_token_hash(credential)
                        if username
                        else USAGE_SOURCE_PLATFORM
                    )
                    if username:
                        await check_account_api_key_rate_limit(source)
                    return username, source
                if scheme.lower() != "basic" or not credential:
                    return None, USAGE_SOURCE_PLATFORM
                try:
                    decoded = base64.b64decode(
                        credential, validate=True,
                    ).decode("utf-8")
                except (binascii.Error, UnicodeDecodeError):
                    return None, USAGE_SOURCE_PLATFORM
                username, sep, password = decoded.partition(":")
                if sep and _check_password(username, password):
                    return username, USAGE_SOURCE_PLATFORM
                return None, USAGE_SOURCE_PLATFORM

        cookies = {}
        for key, value in scope.get("headers", []):
            if key == b"cookie":
                for part in value.decode("latin-1").split(";"):
                    name, _, val = part.strip().partition("=")
                    cookies[name] = val
        token = cookies.get(SESSION_COOKIE)
        if not token:
            return None, USAGE_SOURCE_PLATFORM
        r = _redis()
        username = await r.get(SESS_PREFIX + token)
        if username is None:
            return None, USAGE_SOURCE_PLATFORM
        # 滑动续期
        await r.expire(SESS_PREFIX + token, SESSION_TTL)
        return username, USAGE_SOURCE_PLATFORM


async def _send_unauthorized(send) -> None:
    await send({
        "type": "http.response.start",
        "status": 401,
        "headers": [(b"content-type", b"application/json; charset=utf-8")],
    })
    await send({
        "type": "http.response.body",
        "body": json.dumps(
            {"detail": "未登录或会话已过期，请访问 /login"},
            ensure_ascii=False,
        ).encode(),
    })


async def _send_rate_limited(send) -> None:
    await send({
        "type": "http.response.start",
        "status": 429,
        "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"retry-after", b"60"),
        ],
    })
    await send({
        "type": "http.response.body",
        "body": json.dumps(
            {"detail": "API Key 调用过于频繁，请稍后重试"}, ensure_ascii=False,
        ).encode(),
    })


async def _send_redirect(send, location: str) -> None:
    await send({
        "type": "http.response.start",
        "status": 307,
        "headers": [(b"location", location.encode())],
    })
    await send({"type": "http.response.body", "body": b""})
