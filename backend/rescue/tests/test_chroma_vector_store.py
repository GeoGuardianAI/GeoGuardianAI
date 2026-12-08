import pytest

from ai.embedding_service.bge import (
    EmbeddingModelUnavailableError,
    EmbeddingStoreCompatibilityError,
)
from ai.orchestrator.orchestrator import GeoGuardianOrchestrator
from ai.retrieval_service.explainability import ExplainableAILogger
from ai.retrieval_service.retriever import QueryEmbedder, SOPRetriever
from ai.vector_service.chroma import (
    ChromaCollectionIdentityError,
    ChromaVectorDB,
    MIGRATION_MANIFEST_NAME,
)


EMBEDDING_DIMENSION = 384


def _vector(index=0):
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[index] = 1.0
    return vector


@pytest.fixture
def store(tmp_path):
    database = ChromaVectorDB(
        persist_directory=str(tmp_path / "chroma"),
        collection_name="test_bge_384",
    )
    yield database
    database.close()


def test_collection_creation_uses_explicit_cosine_identity(store):
    assert store.count() == 0
    assert store.collection.metadata["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert store.collection.metadata["embedding_dimension"] == EMBEDDING_DIMENSION
    assert store.collection.configuration["hnsw"]["space"] == "cosine"
    assert store.collection.configuration["embedding_function"] is None


def test_persistent_records_survive_reopening(tmp_path):
    path = str(tmp_path / "persistent")
    first = ChromaVectorDB(persist_directory=path, collection_name="reopen_bge_384")
    first.upsert(
        "document_chunk_0",
        _vector(),
        "Flood evacuation guidance.",
        {"document_id": "document", "source_file": "guide.txt"},
    )
    first.close()

    reopened = ChromaVectorDB(
        persist_directory=path,
        collection_name="reopen_bge_384",
    )
    try:
        assert reopened.count() == 1
        assert reopened.documents[0]["id"] == "document_chunk_0"
        assert reopened.documents[0]["text"] == "Flood evacuation guidance."
    finally:
        reopened.close()


def test_upsert_updates_existing_chunk_without_duplicates(store):
    store.upsert(
        "document_chunk_0",
        _vector(),
        "Old chunk text.",
        {"document_id": "document", "revision": 1},
    )
    store.upsert(
        "document_chunk_0",
        _vector(1),
        "Updated chunk text.",
        {"document_id": "document", "revision": 2},
    )

    assert store.count() == 1
    assert store.documents[0]["text"] == "Updated chunk text."
    assert store.documents[0]["metadata"]["revision"] == 2


def test_document_and_metadata_filters_are_applied(store):
    store.upsert_many([
        {
            "id": "doc-a_chunk_0",
            "vector": _vector(),
            "text": "Flood response plan.",
            "metadata": {
                "document_id": "doc-a",
                "state": "Maharashtra",
            },
        },
        {
            "id": "doc-b_chunk_0",
            "vector": _vector(1),
            "text": "Shelter response plan.",
            "metadata": {
                "document_id": "doc-b",
                "state": "Goa",
            },
        },
    ])

    filtered = store.get_documents(
        filters={"document_id": "doc-a", "state": "Maharashtra"},
    )
    hits = store.similarity_search(
        _vector(),
        top_k=5,
        filters={"document_id": "doc-a"},
    )

    assert [document["id"] for document in filtered] == ["doc-a_chunk_0"]
    assert [hit["id"] for hit in hits] == ["doc-a_chunk_0"]


def test_page_metadata_persists_and_filters_by_page_number(store):
    store.upsert_many([
        {
            "id": "doc-a_chunk_0",
            "vector": _vector(),
            "text": "First page source text.",
            "metadata": {
                "document_id": "doc-a",
                "chunk_id": "doc-a_chunk_0",
                "chunk_index": 0,
                "filename": "guide.pdf",
                "source": "guide.pdf",
                "page_number": 1,
                "start_char": 0,
                "end_char": 23,
                "embedding_provider": "sentence_transformers",
                "embedding_model": "BAAI/bge-small-en-v1.5",
                "embedding_dimension": EMBEDDING_DIMENSION,
            },
        },
        {
            "id": "doc-a_chunk_1",
            "vector": _vector(1),
            "text": "Second page source text.",
            "metadata": {
                "document_id": "doc-a",
                "chunk_id": "doc-a_chunk_1",
                "chunk_index": 1,
                "filename": "guide.pdf",
                "source": "guide.pdf",
                "page_number": 2,
                "start_char": 0,
                "end_char": 24,
                "embedding_provider": "sentence_transformers",
                "embedding_model": "BAAI/bge-small-en-v1.5",
                "embedding_dimension": EMBEDDING_DIMENSION,
            },
        },
    ])

    page_documents = store.get_documents(
        filters={"document_id": "doc-a", "page_number": 2},
        include_embeddings=False,
    )
    page_hits = store.similarity_search(
        _vector(),
        top_k=5,
        filters={"document_id": "doc-a", "page_number": 2},
    )
    class StaticEmbedder(QueryEmbedder):
        def get_embedding(self, query: str) -> list[float]:
            return _vector()

    retrieved = SOPRetriever(store, StaticEmbedder()).retrieve_context(
        "shelter guidance",
        search_mode="vector",
        filters={"document_id": "doc-a", "page_number": 2},
    )

    assert [document["id"] for document in page_documents] == ["doc-a_chunk_1"]
    metadata = page_documents[0]["metadata"]
    assert metadata["page_number"] == 2
    assert metadata["start_char"] == 0
    assert metadata["end_char"] == 24
    assert metadata["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert [hit["id"] for hit in page_hits] == ["doc-a_chunk_1"]
    assert page_hits[0]["metadata"]["page_number"] == 2
    assert "Source: guide.pdf - Page 2" in retrieved["context"]
    citation = retrieved["evidence"]["citations"][0]
    assert citation["page_number"] == 2
    assert citation["chunk_id"] == "doc-a_chunk_1"


def test_null_page_metadata_is_restored_for_txt_records(store):
    store.upsert(
        "txt_chunk_0",
        _vector(),
        "TXT source text.",
        {"document_id": "txt", "filename": "guide.txt", "page_number": None},
    )

    metadata = store.documents[0]["metadata"]

    assert metadata["page_number"] is None
    assert metadata["page_status"] == "document_only"


def test_legacy_pdf_citation_does_not_use_document_page_count(store):
    store.upsert(
        "legacy_chunk_0",
        _vector(),
        "Legacy source passage.",
        {
            "document_id": "legacy",
            "title": "legacy.pdf",
            "pages": 12,
        },
    )

    document = store.documents[0]
    evidence = ExplainableAILogger.compile_evidence([document])
    citation = evidence["citations"][0]

    assert document["metadata"]["page_number"] is None
    assert document["metadata"]["page_status"] == "legacy_page_unknown"
    assert citation["page"] is None
    assert citation["page_number"] is None
    assert citation["page_status"] == "legacy_page_unknown"
    assert evidence["pages"] == []


def test_deleting_document_removes_all_its_chunks(store):
    store.upsert_many([
        {
            "id": "doc-a_chunk_0",
            "vector": _vector(),
            "text": "First chunk.",
            "metadata": {"document_id": "doc-a"},
        },
        {
            "id": "doc-a_chunk_1",
            "vector": _vector(1),
            "text": "Second chunk.",
            "metadata": {"document_id": "doc-a"},
        },
        {
            "id": "doc-b_chunk_0",
            "vector": _vector(2),
            "text": "Other document.",
            "metadata": {"document_id": "doc-b"},
        },
    ])

    assert store.delete_by_document_id("doc-a") == 2
    assert [document["id"] for document in store.documents] == ["doc-b_chunk_0"]
    assert store.delete_by_document_id("missing") == 0


def test_empty_collection_and_missing_document_are_safe(store):
    assert store.documents == []
    assert store.similarity_search(_vector()) == []
    assert store.get_documents(filters={"document_id": "missing"}) == []
    assert store.delete_by_document_id("missing") == 0


def test_dimension_mismatch_is_rejected_before_insertion(store):
    with pytest.raises(ValueError, match="exactly 384"):
        store.upsert(
            "bad_chunk",
            _vector()[:-1],
            "Invalid vector.",
            {"document_id": "bad"},
        )

    assert store.count() == 0


def test_incompatible_page_and_embedding_metadata_are_rejected(store):
    with pytest.raises(ValueError, match="embedding_dimension"):
        store.upsert(
            "bad_dimension",
            _vector(),
            "Invalid metadata dimension.",
            {"embedding_dimension": 1024},
        )
    with pytest.raises(ValueError, match="embedding_model"):
        store.upsert(
            "bad_model",
            _vector(),
            "Invalid metadata model.",
            {"embedding_model": "other/model"},
        )
    with pytest.raises(ValueError, match="embedding_provider"):
        store.upsert(
            "bad_provider",
            _vector(),
            "Invalid metadata provider.",
            {"embedding_provider": "hash_fallback"},
        )
    with pytest.raises(ValueError, match="page_number"):
        store.upsert(
            "bad_page",
            _vector(),
            "Invalid page metadata.",
            {"page_number": 0},
        )

    assert store.count() == 0


def test_existing_collection_with_different_model_identity_is_rejected(
    tmp_path,
):
    path = str(tmp_path / "identity")
    first = ChromaVectorDB(persist_directory=path, collection_name="identity_bge_384")
    first.close()

    with pytest.raises(ChromaCollectionIdentityError, match="identity does not match"):
        ChromaVectorDB(
            persist_directory=path,
            collection_name="identity_bge_384",
            embedding_model="other/model",
        )


def test_legacy_retrieval_modes_remain_available_on_chroma(store):
    store.upsert_many([
        {
            "id": "doc-a_chunk_0",
            "vector": _vector(),
            "text": "Flood evacuation route.",
            "metadata": {"document_id": "doc-a"},
        },
        {
            "id": "doc-b_chunk_0",
            "vector": _vector(1),
            "text": "Shelter staffing plan.",
            "metadata": {"document_id": "doc-b"},
        },
    ])

    keyword_hits = store.search(
        query_vector=_vector(),
        query_text="flood",
        mode="keyword",
        filters={"document_id": "doc-a"},
    )
    hybrid_hits = store.search(
        query_vector=_vector(),
        query_text="flood",
        mode="hybrid",
        filters={"document_id": "doc-a"},
    )

    assert [hit["id"] for hit in keyword_hits] == ["doc-a_chunk_0"]
    assert hybrid_hits[0]["search_type"] == "hybrid"


def test_existing_retriever_supports_document_scope_and_source_metadata(store):
    class StaticEmbedder(QueryEmbedder):
        def get_embedding(self, query: str) -> list[float]:
            if not isinstance(query, str):
                raise TypeError("query must be text")
            return _vector()

    store.upsert_many([
        {
            "id": "doc-a_chunk_0",
            "vector": _vector(),
            "text": "Flood evacuation instructions.",
            "metadata": {
                "document_id": "doc-a",
                "title": "flood-plan.txt",
                "source_file": "flood-plan.txt",
            },
        },
        {
            "id": "doc-b_chunk_0",
            "vector": _vector(1),
            "text": "Shelter setup instructions.",
            "metadata": {
                "document_id": "doc-b",
                "title": "shelter-plan.txt",
                "source_file": "shelter-plan.txt",
            },
        },
    ])
    retriever = SOPRetriever(store, StaticEmbedder())

    selected = retriever.retrieve_context(
        "flood evacuation",
        filters={"document_id": "doc-a"},
    )
    all_documents = retriever.retrieve_context("response instructions")

    assert {hit["metadata"]["document_id"] for hit in selected["hits"]} == {"doc-a"}
    assert "Source: flood-plan.txt" in selected["context"]
    assert retriever.get_document_text("doc-a") == "Flood evacuation instructions."
    assert {
        hit["metadata"]["document_id"] for hit in all_documents["hits"]
    } == {"doc-a", "doc-b"}


def test_retriever_labels_legacy_pdf_page_as_unknown(store):
    class StaticEmbedder(QueryEmbedder):
        def get_embedding(self, query: str) -> list[float]:
            return _vector()

    store.upsert(
        "legacy_chunk_0",
        _vector(),
        "Legacy flood plan passage.",
        {
            "document_id": "legacy",
            "title": "legacy.pdf",
            "pages": 12,
        },
    )
    retriever = SOPRetriever(store, StaticEmbedder())

    context = retriever.retrieve_context(
        "flood plan",
        search_mode="vector",
        filters={"document_id": "legacy"},
    )

    assert "Page unknown (legacy)" in context["context"]
    assert "Page 12" not in context["context"]


def test_chroma_activation_requires_explicit_validated_migration(
    monkeypatch,
    tmp_path,
):
    persist_path = tmp_path / "chroma"
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_PROVIDER", "chromadb")
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE", "pending")
    monkeypatch.setenv("GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY", str(persist_path))

    with pytest.raises(EmbeddingStoreCompatibilityError, match="not 'validated'"):
        GeoGuardianOrchestrator()

    assert not persist_path.exists()


def test_chroma_activation_fails_before_store_creation_without_manifest(
    monkeypatch,
    tmp_path,
):
    persist_path = tmp_path / "chroma"
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_PROVIDER", "chromadb")
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE", "validated")
    monkeypatch.setenv("GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY", str(persist_path))
    monkeypatch.setenv("GEOGUARDIAN_EMBEDDING_PROVIDER", "sentence_transformers")

    with pytest.raises(EmbeddingStoreCompatibilityError, match="manifest is missing"):
        GeoGuardianOrchestrator()

    assert not persist_path.exists()


def test_chroma_activation_requires_real_local_model_inference(
    monkeypatch,
    tmp_path,
):
    persist_path = tmp_path / "chroma"
    persist_path.mkdir()
    (persist_path / MIGRATION_MANIFEST_NAME).write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_PROVIDER", "chromadb")
    monkeypatch.setenv("GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE", "validated")
    monkeypatch.setenv("GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY", str(persist_path))
    monkeypatch.setenv("GEOGUARDIAN_EMBEDDING_PROVIDER", "sentence_transformers")
    monkeypatch.setenv("GEOGUARDIAN_EMBEDDING_CACHE_DIR", str(tmp_path / "empty-cache"))
    monkeypatch.setenv("GEOGUARDIAN_EMBEDDING_LOCAL_ONLY", "true")
    monkeypatch.setenv("GEOGUARDIAN_EMBEDDING_DIMENSION", "384")

    with pytest.raises(EmbeddingModelUnavailableError, match="No hash embeddings"):
        GeoGuardianOrchestrator()

    assert list(persist_path.iterdir()) == [
        persist_path / MIGRATION_MANIFEST_NAME
    ]
