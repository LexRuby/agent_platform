"""知识库向量索引的持久化补偿。"""

import logging
from typing import Any

from agentscope.app._bus_ops import enqueue_index_task

_logger = logging.getLogger("agentforge.knowledge")


async def reconcile_knowledge_collections(
    storage: Any,
    vector_store: Any,
    message_bus: Any,
) -> dict[str, int]:
    """为缺失的向量集合重建索引；已存在的集合不做任何写操作。"""
    user_ids: set[str] = set()
    async for key in storage._client.scan_iter(  # noqa: SLF001
        match="agentscope:user:*:knowledge_base:*",
    ):
        parts = key.split(":")
        if len(parts) == 5:
            user_ids.add(parts[2])

    repaired = 0
    queued = 0
    for user_id in sorted(user_ids):
        try:
            knowledge_bases = await storage.list_knowledge_bases(user_id)
        except Exception:  # noqa: BLE001
            _logger.exception("读取知识库失败，跳过索引补偿: %s", user_id)
            continue
        for record in knowledge_bases:
            collection = record.data.collection_name
            try:
                if await vector_store.has_collection(collection):
                    continue
                await vector_store.create_collection(
                    collection,
                    record.data.embedding_model_config.dimensions,
                )
                repaired += 1
                documents = await storage.list_knowledge_documents(
                    user_id, record.id,
                )
                for document in documents:
                    if document.status != "ready":
                        continue
                    await enqueue_index_task(
                        message_bus, user_id, record.id, document.id,
                    )
                    queued += 1
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "知识库索引补偿失败: user=%s kb=%s", user_id, record.id,
                )
    if repaired or queued:
        _logger.info(
            "知识库索引补偿已排队: collections=%d documents=%d", repaired, queued,
        )
    return {"collections": repaired, "documents": queued}
