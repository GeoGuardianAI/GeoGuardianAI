import sys
import types

import numpy as np
import pytest

from ai.embedding_service.bge import SEMANTIC_DIMENSION
from ai.retrieval_service.cross_encoder import (
    CrossEncoderReranker,
    CrossEncoderUnavailableError,
)
from ai.retrieval_service.explainability import ExplainableAILogger
from ai.retrieval_service.retriever import QueryEmbedder, SOPRetriever
from ai.vector_service.chroma import ChromaVectorDB


def _vector(index=0):
    vector = [0.0] * SEMANTIC_DIMENSION
    vector[index] = 1.0
    return vector


def _record(record_id, text, document_id, page_number, vector_index=0):
    return {
        "id": record_id,
        "vector": _vector(vector_index),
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
            "embedding_dimension": SEMANTIC_DIMENSION,
        },
    }


class StaticEmbedder(QueryEmbedder):
    def get_embedding(self, query):
        return _vector()


class RecordingCrossEncoder:
    provider = "sentence_transformers.CrossEncoder"
    model_name = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    candidate_limit = 20

    def __init__(self, scores=None):
        self.scores = scores or {}
        self.calls = []

    def rerank(self, query, candidates, top_k=None):
        self.calls.append((query, list(candidates), top_k))
        ranked = []
        for candidate in candidates:
            result = dict(candidate)
            score = self.scores.get(candidate["id"], 0.0)
            result["cross_encoder_score"] = score
            result["cross_encoder_model"] = self.model_name
            result["reranking_provider"] = self.provider
            ranked.append(result)
        ranked.sort(key=lambda hit: -hit["cross_encoder_score"])
        return ranked[:top_k]


def _install_fake_sentence_transformers(monkeypatch, constructor):
    module = types.ModuleType("sentence_transformers")
    module.CrossEncoder = constructor
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)


def test_cross_encoder_is_lazy_reused_and_batches_query_passage_pairs(
    monkeypatch,
    tmp_path,
):
    created = []

    class FakeModel:
        def __init__(self, *args, **kwargs):
            self.init_args = args
            self.init_kwargs = kwargs
            self.calls = []

        def predict(self, pairs, **kwargs):
            self.calls.append((pairs, kwargs))
            return np.array([0.2, 0.9])

    def create_model(*args, **kwargs):
        model = FakeModel(*args, **kwargs)
        created.append(model)
        return model

    _install_fake_sentence_transformers(monkeypatch, create_model)
    reranker = CrossEncoderReranker(
        cache_dir=str(tmp_path / "cache"),
        local_files_only=True,
        candidate_limit=5,
        batch_size=2,
    )
    candidates = [
        {"id": "a", "text": "first passage", "metadata": {"page_number": 1}},
        {"id": "b", "text": "second passage", "rrf_score": 0.3},
    ]

    assert reranker.loaded is False
    ranked = reranker.rerank("evacuation", candidates, top_k=2)
    reranker.rerank("evacuation", candidates, top_k=2)

    assert len(created) == 1
    assert created[0].init_kwargs["local_files_only"] is True
    assert created[0].init_kwargs["cache_folder"] == str(tmp_path / "cache")
    pairs, kwargs = created[0].calls[0]
    assert pairs == [
        ("evacuation", "first passage"),
        ("evacuation", "second passage"),
    ]
    assert kwargs["batch_size"] == 2
    assert kwargs["convert_to_numpy"] is True
    assert [hit["id"] for hit in ranked] == ["b", "a"]
    assert ranked[1]["metadata"]["page_number"] == 1
    assert ranked[0]["cross_encoder_model"] == reranker.model_name
    assert "confidence" not in ranked[0]


def test_cross_encoder_candidate_limit_and_local_only_failure(
    monkeypatch,
    tmp_path,
):
    constructor_args = []

    def unavailable(*args, **kwargs):
        constructor_args.append((args, kwargs))
        raise FileNotFoundError("weights are not cached")

    _install_fake_sentence_transformers(monkeypatch, unavailable)
    reranker = CrossEncoderReranker(
        cache_dir=str(tmp_path / "offline-cache"),
        local_files_only=True,
        candidate_limit=1,
        batch_size=1,
    )

    with pytest.raises(CrossEncoderUnavailableError, match="local cache"):
        reranker.rerank(
            "shelter",
            [
                {"id": "a", "text": "first passage"},
                {"id": "b", "text": "second passage"},
            ],
        )

    assert constructor_args[0][1]["local_files_only"] is True
    assert constructor_args[0][1]["cache_folder"] == str(
        tmp_path / "offline-cache"
    )


def test_disabled_reranking_keeps_hybrid_rrf_order_and_reports_disabled(tmp_path):
    store = ChromaVectorDB(
        persist_directory=str(tmp_path / "disabled"),
        collection_name="rerank_disabled_test",
        reranking_enabled=False,
    )
    try:
        store.upsert_many([
            _record("a_chunk_0", "Azimuthal levee plan.", "a", 1, 1),
            _record("b_chunk_0", "Evacuation shelter plan.", "b", 2, 0),
        ])
        result = SOPRetriever(store, StaticEmbedder()).retrieve_context(
            "azimuthal",
            top_k=2,
        )

        assert [hit["id"] for hit in result["hits"]] == [
            "a_chunk_0",
            "b_chunk_0",
        ]
        assert result["reranking"] == {"status": "disabled", "enabled": False}
        assert all(hit["reranking_status"] == "disabled" for hit in result["hits"])
    finally:
        store.close()


def test_reranking_reorders_candidates_preserves_metadata_and_scope(tmp_path):
    reranker = RecordingCrossEncoder(
        {"b_chunk_0": -0.5, "b_chunk_1": 0.8}
    )
    reranker.candidate_limit = 20
    store = ChromaVectorDB(
        persist_directory=str(tmp_path / "applied"),
        collection_name="rerank_applied_test",
        reranking_enabled=True,
        reranker=reranker,
    )
    try:
        store.upsert_many([
            _record("a_chunk_0", "Azimuthal evacuation route.", "a", 3, 1),
            _record("b_chunk_0", "Azimuthal shelter route.", "b", 4, 0),
            _record("b_chunk_1", "Azimuthal staging route.", "b", 5, 0),
        ])

        result = SOPRetriever(store, StaticEmbedder()).retrieve_context(
            "azimuthal",
            top_k=2,
            filters={"document_id": "b"},
        )

        assert [hit["id"] for hit in result["hits"]] == [
            "b_chunk_1",
            "b_chunk_0",
        ]
        hit = result["hits"][0]
        assert hit["cross_encoder_score"] == 0.8
        assert hit["semantic_score"] is not None
        assert hit["bm25_score"] is not None
        assert hit["rrf_score"] is not None
        assert hit["metadata"]["page_number"] == 5
        assert hit["metadata"]["document_id"] == "b"
        assert result["reranking"]["status"] == "applied"
        assert result["reranking"]["score_semantics"] == "uncalibrated_relevance"
        assert ExplainableAILogger.calculate_confidence(result["hits"]) == result[
            "confidence"
        ]
        assert "confidence" not in hit
        assert reranker.calls[0][0] == "azimuthal"
        assert len(reranker.calls[0][1]) == 2
    finally:
        store.close()


def test_unavailable_reranking_reports_failure_and_retains_rrf_order(tmp_path):
    class UnavailableReranker(RecordingCrossEncoder):
        def rerank(self, query, candidates, top_k=None):
            raise CrossEncoderUnavailableError("weights missing in local cache")

    reranker = UnavailableReranker()
    store = ChromaVectorDB(
        persist_directory=str(tmp_path / "unavailable"),
        collection_name="rerank_unavailable_test",
        reranking_enabled=True,
        reranker=reranker,
    )
    try:
        store.upsert_many([
            _record("a_chunk_0", "Azimuthal levee plan.", "a", 1, 1),
            _record("b_chunk_0", "Evacuation shelter plan.", "b", 2, 0),
        ])

        result = SOPRetriever(store, StaticEmbedder()).retrieve_context(
            "azimuthal",
            top_k=2,
        )

        assert [hit["id"] for hit in result["hits"]] == [
            "a_chunk_0",
            "b_chunk_0",
        ]
        assert result["reranking"]["status"] == "unavailable"
        assert "weights missing" in result["reranking"]["error"]
        assert all(
            hit["reranking_status"] == "unavailable"
            for hit in result["hits"]
        )
        assert all("cross_encoder_score" not in hit for hit in result["hits"])
    finally:
        store.close()


def test_reranker_candidate_limit_leaves_tail_in_rrf_order(tmp_path):
    reranker = RecordingCrossEncoder({"a_chunk_0": 0.2})
    reranker.candidate_limit = 1
    store = ChromaVectorDB(
        persist_directory=str(tmp_path / "limit"),
        collection_name="rerank_limit_test",
        reranking_enabled=True,
        reranker=reranker,
    )
    try:
        store.upsert_many([
            _record("a_chunk_0", "Azimuthal levee plan.", "a", 1, 1),
            _record("b_chunk_0", "Evacuation shelter plan.", "b", 2, 0),
        ])

        hits = store.search(_vector(), "azimuthal", top_k=2)

        assert len(reranker.calls[0][1]) == 1
        assert hits[0]["reranking_status"] == "applied"
        assert hits[1]["reranking_status"] == "not_reranked_candidate_limit"
    finally:
        store.close()


def test_reranking_no_candidates_is_reported_as_not_run(tmp_path):
    store = ChromaVectorDB(
        persist_directory=str(tmp_path / "empty"),
        collection_name="rerank_empty_test",
        reranking_enabled=True,
        reranker=RecordingCrossEncoder(),
    )
    try:
        result = SOPRetriever(store, StaticEmbedder()).retrieve_context(
            "anything",
            top_k=2,
        )
        assert result["hits"] == []
        assert result["reranking"]["status"] == "not_run"
    finally:
        store.close()
