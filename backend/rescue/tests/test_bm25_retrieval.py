import pytest

from ai.retrieval_service.bm25 import (
    BM25Index,
    reciprocal_rank_fusion,
    tokenize,
)
from ai.retrieval_service.explainability import ExplainableAILogger
from ai.retrieval_service.retriever import QueryEmbedder, SOPRetriever
from ai.vector_service.chroma import ChromaVectorDB


EMBEDDING_DIMENSION = 384


def _vector(index=0):
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[index] = 1.0
    return vector


def _record(record_id, text, document_id, page_number):
    return {
        "id": record_id,
        "text": text,
        "metadata": {
            "document_id": document_id,
            "chunk_id": record_id,
            "chunk_index": 0,
            "filename": f"{document_id}.pdf",
            "source": f"{document_id}.pdf",
            "page_number": page_number,
            "start_char": 0,
            "end_char": len(text),
            "embedding_provider": "sentence_transformers",
            "embedding_model": "BAAI/bge-small-en-v1.5",
            "embedding_dimension": EMBEDDING_DIMENSION,
        },
    }


@pytest.fixture
def store(tmp_path):
    database = ChromaVectorDB(
        persist_directory=str(tmp_path / "chroma"),
        collection_name="bm25_test_bge_384",
        candidate_count=2,
        rrf_k=1,
    )
    yield database
    database.close()


class StaticSemanticEmbedder(QueryEmbedder):
    def get_embedding(self, query: str) -> list[float]:
        if not isinstance(query, str):
            raise TypeError("query must be text")
        return _vector()


def test_bm25_scores_real_token_matches_and_ranks_term_frequency():
    documents = [
        _record("frequent", "evacuation flood flood flood", "doc-a", 1),
        _record("single", "flood", "doc-b", 1),
        _record("unrelated", "shelter response", "doc-c", 1),
    ]
    index = BM25Index()

    assert index.refresh(documents)
    hits = index.search("FLOOD", top_k=5)

    assert [hit["id"] for hit in hits] == ["frequent", "single"]
    assert hits[0]["bm25_score"] > hits[1]["bm25_score"]
    assert hits[0]["retrieval_method"] == "bm25"
    assert hits[0]["metadata"]["page_number"] == 1
    assert tokenize("Flood-warning, evacuation!") == [
        "flood",
        "warning",
        "evacuation",
    ]


def test_bm25_filters_documents_and_pages_and_handles_empty_query():
    index = BM25Index()
    index.refresh([
        _record("a_chunk_0", "A unique levee term.", "doc-a", 2),
        _record("b_chunk_0", "A unique levee term.", "doc-b", 3),
    ])

    hits = index.search(
        "levee",
        filters={"document_id": "doc-a", "page_number": 2},
    )

    assert [hit["id"] for hit in hits] == ["a_chunk_0"]
    assert index.search("   ") == []
    assert index.search("levee", filters={"document_id": "missing"}) == []


def test_bm25_refresh_tracks_updates_and_deletions_without_stale_hits():
    index = BM25Index()
    original = [_record("doc_chunk_0", "Flood evacuation route.", "doc", 1)]

    assert index.refresh(original)
    assert [hit["id"] for hit in index.search("flood")] == ["doc_chunk_0"]
    assert not index.refresh(original)

    updated = [_record("doc_chunk_0", "Shelter setup route.", "doc", 1)]
    assert index.refresh(updated)
    assert index.search("flood") == []
    assert [hit["id"] for hit in index.search("shelter")] == ["doc_chunk_0"]

    assert index.refresh([])
    assert index.size == 0
    assert index.search("shelter") == []


def test_reciprocal_rank_fusion_merges_and_deduplicates_with_provenance():
    semantic = [
        {
            "id": "doc-b_chunk_0",
            "text": "Semantic first.",
            "metadata": {"document_id": "doc-b"},
            "score": 0.95,
        },
        {
            "id": "doc-a_chunk_0",
            "text": "Keyword and semantic match.",
            "metadata": {
                "document_id": "doc-a",
                "page_number": 4,
                "start_char": 8,
                "end_char": 35,
            },
            "score": 0.7,
        },
    ]
    bm25 = [
        {
            "id": "doc-a_chunk_0",
            "text": "Keyword and semantic match.",
            "metadata": {
                "document_id": "doc-a",
                "page_number": 4,
                "start_char": 8,
                "end_char": 35,
            },
            "score": 2.4,
        },
        {
            "id": "doc-c_chunk_0",
            "text": "Keyword only.",
            "metadata": {"document_id": "doc-c"},
            "score": 1.2,
        },
    ]

    results = reciprocal_rank_fusion(semantic, bm25, top_k=3, rrf_k=1)
    selected_scope = reciprocal_rank_fusion(
        semantic,
        bm25,
        top_k=3,
        rrf_k=1,
        filters={"document_id": "doc-a"},
    )

    assert [hit["id"] for hit in results] == [
        "doc-a_chunk_0",
        "doc-b_chunk_0",
        "doc-c_chunk_0",
    ]
    merged = results[0]
    assert merged["semantic_score"] == 0.7
    assert merged["bm25_score"] == 2.4
    assert merged["rrf_score"] == pytest.approx((1 / 3) + (1 / 2))
    assert merged["retrieval_methods"] == ["semantic", "bm25"]
    assert [entry["method"] for entry in merged["ranking_provenance"]] == [
        "semantic",
        "bm25",
    ]
    assert merged["metadata"]["page_number"] == 4
    assert merged["metadata"]["start_char"] == 8
    assert [hit["id"] for hit in selected_scope] == ["doc-a_chunk_0"]
    assert ExplainableAILogger.calculate_confidence([results[2]]) == 0.0


def test_reciprocal_rank_fusion_counts_duplicate_ids_once_per_method():
    duplicate = {
        "id": "same_chunk",
        "text": "Same source text.",
        "metadata": {"document_id": "doc"},
        "score": 0.8,
    }

    results = reciprocal_rank_fusion(
        [duplicate, dict(duplicate, score=0.1)],
        [duplicate],
        top_k=5,
        rrf_k=1,
    )

    assert len(results) == 1
    assert results[0]["rrf_score"] == pytest.approx(1.0)
    assert [item["rank"] for item in results[0]["ranking_provenance"]] == [1, 1]


def test_chroma_hybrid_uses_bm25_and_semantic_rrf_with_shared_filters(store):
    assert store.candidate_count == 2
    assert store.rrf_k == 1
    store.upsert_many([
        {
            **_record("doc-a_chunk_0", "Azimuthal levee contingency.", "doc-a", 3),
            "vector": _vector(1),
        },
        {
            **_record("doc-b_chunk_0", "Evacuation shelter guidance.", "doc-b", 2),
            "vector": _vector(0),
        },
    ])

    semantic = store.search(
        _vector(),
        "azimuthal",
        top_k=2,
        mode="vector",
    )
    lexical = store.search(
        _vector(),
        "azimuthal",
        top_k=2,
        mode="keyword",
    )
    hybrid = store.search(
        _vector(),
        "azimuthal",
        top_k=2,
        mode="hybrid",
    )

    assert semantic[0]["id"] == "doc-b_chunk_0"
    assert [hit["id"] for hit in lexical] == ["doc-a_chunk_0"]
    assert [hit["id"] for hit in hybrid] == [
        "doc-a_chunk_0",
        "doc-b_chunk_0",
    ]
    assert hybrid[0]["retrieval_methods"] == ["semantic", "bm25"]
    assert hybrid[0]["metadata"]["page_number"] == 3
    assert hybrid[0]["metadata"]["start_char"] == 0
    assert hybrid[0]["metadata"]["embedding_model"] == "BAAI/bge-small-en-v1.5"

    selected_document = SOPRetriever(store, StaticSemanticEmbedder()).retrieve_context(
        "azimuthal",
        top_k=2,
        search_mode="hybrid",
        filters={"document_id": "doc-b"},
    )
    selected_page = SOPRetriever(store, StaticSemanticEmbedder()).retrieve_context(
        "azimuthal",
        top_k=2,
        search_mode="hybrid",
        filters={"document_id": "doc-a", "page_number": 3},
    )

    assert {
        hit["metadata"]["document_id"]
        for hit in selected_document["hits"]
    } == {"doc-b"}
    assert [hit["id"] for hit in selected_page["hits"]] == ["doc-a_chunk_0"]
    assert selected_page["evidence"]["citations"][0]["page_number"] == 3


def test_chroma_hybrid_rejects_query_vectors_from_another_dimension(store):
    with pytest.raises(ValueError, match="exactly 384"):
        store.search(
            [0.0] * 1024,
            "flood",
            mode="hybrid",
        )


def test_chroma_bm25_refreshes_after_upsert_and_document_deletion(store):
    record = _record("doc-a_chunk_0", "Unique flood lexeme.", "doc-a", 1)
    store.upsert(
        record["id"],
        _vector(),
        record["text"],
        record["metadata"],
    )
    assert [hit["id"] for hit in store.search(
        _vector(),
        "lexeme",
        mode="keyword",
    )] == ["doc-a_chunk_0"]

    store.upsert(
        record["id"],
        _vector(),
        "Updated shelter source.",
        record["metadata"],
    )
    assert store.search(_vector(), "lexeme", mode="keyword") == []
    assert [hit["id"] for hit in store.search(
        _vector(),
        "shelter",
        mode="hybrid",
    )] == ["doc-a_chunk_0"]

    assert store.delete_by_document_id("doc-a") == 1
    assert store.search(_vector(), "shelter", mode="keyword") == []
    assert store.search(_vector(), "   ", mode="hybrid") == []
