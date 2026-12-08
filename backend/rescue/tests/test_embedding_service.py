from concurrent.futures import ThreadPoolExecutor
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from ai.embedding_service.bge import (
    BGEEmbeddingModel,
    EmbeddingModelUnavailableError,
    EmbeddingStoreCompatibilityError,
)
from ai.orchestrator.orchestrator import GeoGuardianOrchestrator


class MockSentenceTransformer:
    def __init__(self, _model_name, **_kwargs):
        self.encode_calls = []

    def get_sentence_embedding_dimension(self):
        return 384

    def encode(self, texts, **kwargs):
        self.encode_calls.append((list(texts), kwargs))
        return np.ones((len(texts), 384), dtype=np.float32)


def _mock_sentence_transformers(monkeypatch, factory):
    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(SentenceTransformer=factory),
    )


def test_semantic_model_initializes_lazily_and_is_reused(monkeypatch, tmp_path):
    created = []

    def factory(model_name, **kwargs):
        created.append((model_name, kwargs))
        return MockSentenceTransformer(model_name, **kwargs)

    _mock_sentence_transformers(monkeypatch, factory)
    embedder = BGEEmbeddingModel(
        provider="sentence_transformers",
        cache_dir=str(tmp_path),
    )

    assert created == []
    assert embedder.provider == "uninitialized"
    first = embedder.get_embedding("query text")
    second = embedder.get_embeddings(["document one", "document two"])

    assert len(created) == 1
    assert created[0][0] == "BAAI/bge-small-en-v1.5"
    assert created[0][1] == {
        "cache_folder": str(tmp_path),
        "local_files_only": True,
    }
    assert embedder.provider == "sentence_transformers"
    assert len(first) == 384
    assert all(len(vector) == 384 for vector in second)


def test_semantic_single_and_batch_embeddings_are_unit_normalized(monkeypatch):
    _mock_sentence_transformers(
        monkeypatch,
        lambda _model_name, **_kwargs: MockSentenceTransformer(_model_name),
    )
    embedder = BGEEmbeddingModel(provider="sentence_transformers")

    query_vector = embedder.get_embedding("query")
    document_vectors = embedder.get_embeddings(["first passage", "second passage"])

    assert len(query_vector) == 384
    assert all(len(vector) == 384 for vector in document_vectors)
    assert np.linalg.norm(query_vector) == pytest.approx(1.0)
    assert all(np.linalg.norm(vector) == pytest.approx(1.0) for vector in document_vectors)


def test_query_and_document_embeddings_use_same_model_and_preprocessing(monkeypatch):
    _mock_sentence_transformers(
        monkeypatch,
        lambda _model_name, **_kwargs: MockSentenceTransformer(_model_name),
    )
    embedder = BGEEmbeddingModel(
        provider="sentence_transformers",
        model_name="BAAI/bge-small-en-v1.5",
        batch_size=7,
    )

    embedder.get_embedding("same input")
    embedder.get_embeddings(["same input"])

    assert embedder.model.encode_calls[0][0] == ["same input"]
    assert embedder.model.encode_calls[1][0] == ["same input"]
    assert embedder.model.encode_calls[0][1] == embedder.model.encode_calls[1][1]
    assert embedder.model.encode_calls[0][1]["batch_size"] == 7
    assert embedder.embedding_model == "BAAI/bge-small-en-v1.5"


def test_semantic_initialization_failure_is_explicit_and_never_uses_hash(
    monkeypatch,
    tmp_path,
):
    calls = []

    def unavailable_model(*_args, **_kwargs):
        calls.append(True)
        raise FileNotFoundError("weights are not cached")

    _mock_sentence_transformers(monkeypatch, unavailable_model)
    embedder = BGEEmbeddingModel(
        provider="sentence_transformers",
        cache_dir=str(tmp_path),
    )

    with pytest.raises(EmbeddingModelUnavailableError, match="No hash embeddings"):
        embedder.get_embedding("query")

    assert embedder.provider == "unavailable"
    assert embedder.initialized is True
    assert embedder.model is None
    assert calls == [True]
    with pytest.raises(EmbeddingModelUnavailableError):
        embedder.initialize()
    assert calls == [True]


def test_semantic_model_dimension_mismatch_is_not_reported_as_success(monkeypatch):
    class WrongDimensionModel(MockSentenceTransformer):
        def get_sentence_embedding_dimension(self):
            return 1024

    _mock_sentence_transformers(
        monkeypatch,
        lambda _model_name, **_kwargs: WrongDimensionModel(_model_name),
    )
    embedder = BGEEmbeddingModel(provider="sentence_transformers")

    with pytest.raises(EmbeddingModelUnavailableError):
        embedder.initialize()

    assert embedder.provider == "unavailable"
    assert embedder.model is None


def test_concurrent_initialization_loads_semantic_model_once(monkeypatch):
    created = []

    def factory(model_name, **kwargs):
        time.sleep(0.02)
        created.append(model_name)
        return MockSentenceTransformer(model_name, **kwargs)

    _mock_sentence_transformers(monkeypatch, factory)
    embedder = BGEEmbeddingModel(provider="sentence_transformers")

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda _index: embedder.initialize(), range(8)))

    assert created == ["BAAI/bge-small-en-v1.5"]
    assert embedder.provider == "sentence_transformers"


def test_legacy_hash_provider_preserves_existing_vector_shape(monkeypatch):
    monkeypatch.delenv("GEOGUARDIAN_EMBEDDING_PROVIDER", raising=False)
    embedder = BGEEmbeddingModel()

    query_vector = embedder.get_embedding("legacy query")
    document_vectors = embedder.get_embeddings(["legacy document"])

    assert embedder.provider == "hash_fallback"
    assert embedder.embedding_model == "legacy_hash_v1"
    assert len(query_vector) == 1024
    assert len(document_vectors[0]) == 1024


def test_semantic_provider_is_blocked_by_current_json_store_dimension(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv(
        "GEOGUARDIAN_EMBEDDING_PROVIDER",
        "sentence_transformers",
    )
    monkeypatch.setenv(
        "GEOGUARDIAN_VECTOR_DATABASE_PATH",
        str(tmp_path / "vector-index"),
    )

    with pytest.raises(
        EmbeddingStoreCompatibilityError,
        match="migrates the vector store",
    ):
        GeoGuardianOrchestrator()
