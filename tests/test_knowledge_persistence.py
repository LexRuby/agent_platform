import json
from types import SimpleNamespace

import fakeredis
import pytest

from agentscope.rag import Chunk, QdrantStore
from agentscope.rag._vdb._vector_store import VectorRecord

from app.knowledge_persistence import reconcile_knowledge_collections


@pytest.mark.asyncio
async def test_qdrant_records_survive_store_restart(tmp_path):
    path = str(tmp_path / "qdrant")
    record = VectorRecord(
        vector=[1.0, 0.0],
        document_id="doc-1",
        chunk=Chunk(
            content={"type": "text", "text": "持久化知识"},
            source="demo.txt", chunk_index=0, total_chunks=1,
        ),
    )
    async with QdrantStore(path=path) as store:
        await store.create_collection("kb-demo", 2)
        await store.insert("kb-demo", [record])

    async with QdrantStore(path=path) as reopened:
        results = await reopened.search("kb-demo", [1.0, 0.0])
        assert len(results) == 1
        assert results[0].document_id == "doc-1"
        assert results[0].chunk.content.text == "持久化知识"


@pytest.mark.asyncio
async def test_reconcile_only_rebuilds_missing_collections(monkeypatch):
    client = fakeredis.FakeAsyncRedis(decode_responses=True)
    kb_missing = SimpleNamespace(
        id="missing",
        data=SimpleNamespace(
            collection_name="kb_missing",
            embedding_model_config=SimpleNamespace(dimensions=2),
        ),
    )
    kb_existing = SimpleNamespace(
        id="existing",
        data=SimpleNamespace(
            collection_name="kb_existing",
            embedding_model_config=SimpleNamespace(dimensions=2),
        ),
    )
    await client.set(
        "agentscope:user:alice:knowledge_base:missing", json.dumps({}),
    )
    storage = SimpleNamespace(
        _client=client,
        list_knowledge_bases=lambda user: _async_value([kb_missing, kb_existing]),
        list_knowledge_documents=lambda user, kb_id: _async_value([
            SimpleNamespace(id="doc-ready", status="ready"),
            SimpleNamespace(id="doc-error", status="error"),
        ]),
    )

    class Vectors:
        def __init__(self):
            self.created = []

        async def has_collection(self, name):
            return name == "kb_existing"

        async def create_collection(self, name, dimensions):
            self.created.append((name, dimensions))

    queued = []

    async def enqueue(bus, user, kb_id, doc_id):
        queued.append((user, kb_id, doc_id))

    monkeypatch.setattr("app.knowledge_persistence.enqueue_index_task", enqueue)
    result = await reconcile_knowledge_collections(storage, Vectors(), object())
    assert result == {"collections": 1, "documents": 1}
    assert queued == [("alice", "missing", "doc-ready")]


async def _async_value(value):
    return value
