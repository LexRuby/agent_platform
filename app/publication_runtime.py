"""发布物的固定模型配置与调用账号凭证解析。"""

import json
from typing import Any


def runtime_model_view(config: dict, credential_type: str = "") -> dict:
    model_type = str(config.get("type") or "")
    return {
        "type": model_type,
        "credential_type": credential_type or model_type,
        "model": str(config.get("model") or ""),
        "parameters": dict(config.get("parameters") or {}),
    }


async def find_agent_model(
    storage: Any,
    user_id: str,
    agent_ids: set[str],
) -> dict | None:
    records = []
    pattern = f"agentscope:user:{user_id}:session:*"
    async for key in storage._client.scan_iter(match=pattern):  # noqa: SLF001
        if key.endswith(":messages"):
            continue
        raw = await storage._client.get(key)  # noqa: SLF001
        try:
            record = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            continue
        if record.get("agent_id") not in agent_ids:
            continue
        config = (record.get("config") or {}).get("chat_model_config")
        if isinstance(config, dict) and config.get("model") and config.get("type"):
            records.append(record)
    records.sort(
        key=lambda item: item.get("updated_at") or item.get("created_at") or "",
        reverse=True,
    )
    if not records:
        return None
    return (records[0].get("config") or {}).get("chat_model_config")


async def capture_publication_model(
    storage: Any,
    owner: str,
    source_agent_id: str,
) -> dict:
    config = await find_agent_model(storage, owner, {source_agent_id})
    if config is None:
        raise ValueError(
            "请先在平台内为该智能体创建一个会话并选择模型，再发布版本",
        )
    credential_id = str(config.get("credential_id") or "")
    credential_type = str(config.get("type") or "")
    if credential_id:
        credential = await storage.get_credential(owner, credential_id)
        if credential is None:
            raise ValueError("源智能体会话使用的模型凭证已删除，请重新配置后再发布")
        credential_type = str(credential.data.get("type") or credential_type)
    return runtime_model_view(config, credential_type)


def _credential_sort_key(record: Any) -> tuple[str, str]:
    created_at = getattr(record, "created_at", "") or ""
    return str(created_at), str(getattr(record, "id", "") or "")


async def materialize_publication_model(
    storage: Any,
    caller: str,
    runtime: dict,
) -> dict:
    model = str(runtime.get("model") or "")
    model_type = str(runtime.get("type") or "")
    credential_type = str(runtime.get("credential_type") or model_type)
    if not model or not model_type or not credential_type:
        raise ValueError("发布物的模型配置不完整，请重新发布该版本")

    credentials = [
        record for record in await storage.list_credentials(caller)
        if isinstance(getattr(record, "data", None), dict)
        and record.data.get("type") == credential_type
    ]
    if not credentials:
        raise ValueError(
            f"当前账号没有该发布物所需的 {credential_type} 内部模型凭证，"
            "请先在「凭据」页面配置；对外 API Key 不能代替模型凭证",
        )
    credentials.sort(key=_credential_sort_key)
    credential = credentials[0]
    return {
        "type": model_type,
        "credential_id": credential.id,
        "model": model,
        "parameters": dict(runtime.get("parameters") or {}),
    }


def same_published_model(session_config: Any, runtime: dict) -> bool:
    config = getattr(session_config, "chat_model_config", None)
    if config is None:
        return False
    if hasattr(config, "model_dump"):
        config = config.model_dump(mode="json")
    if not isinstance(config, dict):
        return False
    return (
        config.get("model") == runtime.get("model")
        and config.get("type") == runtime.get("type")
        and (config.get("parameters") or {}) == (runtime.get("parameters") or {})
    )
