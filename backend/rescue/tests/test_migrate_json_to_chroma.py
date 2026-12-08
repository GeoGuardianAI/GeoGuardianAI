import hashlib
import json
from datetime import datetime

import pytest

from ai.embedding_service.bge import (
    DEFAULT_MODEL_NAME,
    LEGACY_HASH_DIMENSION,
    LEGACY_PROVIDER,
    SEMANTIC_DIMENSION,
    SEMANTIC_PROVIDER,
)
from ai.vector_service.chroma import ChromaVectorDB
from scripts.migrate_json_to_chroma import (
    load_and_validate_source,
    migrate_json_to_chroma,
)


class MockSemanticEmbedder:
    provider = SEMANTIC_PROVIDER
    embedding_model = DEFAULT_MODEL_NAME
    embedding_dimension = 384

    def __init__(self):
        self.initialized = False
        self.embedded_texts = []

    def initialize(self):
        self.initialized = True

    def get_embeddings(self, texts):
        self.embedded_texts.extend(texts)
        vector = [0.0] * self.embedding_dimension
        vector[0] = 0.6
        vector[1] = 0.8
        return [vector[:] for _text in texts]


class FailedSemanticEmbedder:
    provider = "unavailable"
    embedding_model = DEFAULT_MODEL_NAME
    embedding_dimension = 384

    def initialize(self):
        raise RuntimeError("model weights are not cached")


def _write_source(path, records=None):
    records = records or [
        {
            "id": f"document-{index}_chunk_0",
            "vector": [1.0] + [0.0] * 1023,
            "text": f"Disaster response evidence {index}.",
            "metadata": {
                "document_id": f"document-{index}",
                "title": f"guide-{index}.txt",
                "embedding_provider": "hash_fallback",
                "embedding_model": "legacy_hash_v1",
                "embedding_dimension": 1024,
                "storage_backend": "local_json",
            },
        }
        for index in range(2)
    ]
    path.write_text(json.dumps(records), encoding="utf-8")
    return records


def _source_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_dry_run_validates_source_without_creating_target_or_changing_source(
    tmp_path,
):
    source_path = tmp_path / "qdrant_db.json"
    records = _write_source(source_path)
    target_path = tmp_path / "chroma"
    before_hash = _source_sha(source_path)

    report = migrate_json_to_chroma(
        source_path=source_path,
        persist_directory=str(target_path),
    )

    assert report["mode"] == "dry_run"
    assert report["migration_status"] == "validated_source_only"
    assert report["source"]["record_count"] == len(records)
    assert report["source"]["embedding_providers"] == ["hash_fallback"]
    assert report["source"]["embedding_dimensions"] == [1024]
    assert report["source"]["embedding_provider"] == LEGACY_PROVIDER
    assert report["source"]["embedding_dimension"] == LEGACY_HASH_DIMENSION
    assert report["target"]["embedding_provider"] == SEMANTIC_PROVIDER
    assert report["target"]["embedding_model"] == DEFAULT_MODEL_NAME
    assert report["target"]["embedding_dimension"] == SEMANTIC_DIMENSION
    assert report["validation"]["chunk_ids_valid"] is True
    assert report["validation"]["document_ids_match_chunk_prefix"] is True
    assert report["validation"]["source_vectors_reused"] is False
    assert datetime.fromisoformat(report["migration_timestamp"])
    assert not target_path.exists()
    assert _source_sha(source_path) == before_hash


def test_source_validation_accepts_legacy_chunk_id_and_document_relationship(tmp_path):
    source_path = tmp_path / "legacy.json"
    records = _write_source(source_path)
    source_path.write_text(json.dumps(records), encoding="utf-8")

    source = load_and_validate_source(source_path)

    assert source["records"][0]["document_id"] == "document-0"
    assert source["records"][0]["chunk_number"] == 0
    assert source["source_provider"] == LEGACY_PROVIDER
    assert source["source_dimension"] == LEGACY_HASH_DIMENSION


@pytest.mark.parametrize(
    "record_id",
    [
        "document-0",
        "document-0_chunk_x",
        "document-0_chunk_-1",
        "document-0_chunk_01",
    ],
)
def test_source_validation_rejects_invalid_chunk_ids(tmp_path, record_id):
    source_path = tmp_path / "invalid_chunk_id.json"
    records = _write_source(source_path)
    records[0]["id"] = record_id
    source_path.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(ValueError, match="must follow"):
        load_and_validate_source(source_path)


def test_source_validation_rejects_mismatched_document_id_prefix(tmp_path):
    source_path = tmp_path / "mismatched_document_id.json"
    records = _write_source(source_path)
    records[0]["metadata"]["document_id"] = "another-document"
    source_path.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(ValueError, match="does not match metadata.document_id"):
        load_and_validate_source(source_path)


def test_source_validation_rejects_missing_document_id(tmp_path):
    source_path = tmp_path / "missing_document_id.json"
    records = _write_source(source_path)
    records[0]["metadata"].pop("document_id")
    source_path.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(ValueError, match="document_id.*non-empty string"):
        load_and_validate_source(source_path)


def test_source_validation_rejects_unexpected_provider(tmp_path):
    source_path = tmp_path / "unexpected_provider.json"
    records = _write_source(source_path)
    records[1]["metadata"]["embedding_provider"] = "sentence_transformers"
    source_path.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(ValueError, match="must be 'hash_fallback'"):
        load_and_validate_source(source_path)


def test_source_validation_rejects_unexpected_vector_dimension(tmp_path):
    source_path = tmp_path / "unexpected_dimension.json"
    records = _write_source(source_path)
    records[1]["vector"] = [1.0] * SEMANTIC_DIMENSION
    records[1]["metadata"]["embedding_dimension"] = SEMANTIC_DIMENSION
    source_path.write_text(json.dumps(records), encoding="utf-8")

    with pytest.raises(ValueError, match="exactly 1024 values"):
        load_and_validate_source(source_path)


def test_missing_legacy_model_metadata_is_recorded_without_inference(tmp_path):
    source_path = tmp_path / "missing_legacy_model.json"
    records = _write_source(source_path)
    for record in records:
        record["metadata"].pop("embedding_model")
        record["metadata"].pop("embedding_dimension")
    source_path.write_text(json.dumps(records), encoding="utf-8")

    source = load_and_validate_source(source_path)

    assert source["source_provider"] == LEGACY_PROVIDER
    assert source["source_dimension"] == LEGACY_HASH_DIMENSION
    assert source["source_embedding_model_metadata"] == {
        "status": "missing",
        "missing_record_count": len(records),
        "declared_models": [],
    }
    assert source["source_dimension_metadata_missing_record_count"] == len(records)
    assert all(record["source_model"] is None for record in source["records"])
    assert all(
        record["source_model_metadata_status"] == "missing"
        for record in source["records"]
    )


def test_migration_reembeds_text_and_is_idempotent_after_reopen(tmp_path):
    source_path = tmp_path / "qdrant_db.json"
    source_records = _write_source(source_path)
    for record in source_records:
        record["metadata"].pop("embedding_model")
        record["metadata"].pop("embedding_dimension")
    source_path.write_text(json.dumps(source_records), encoding="utf-8")
    target_path = tmp_path / "chroma"
    before_hash = _source_sha(source_path)
    embedder = MockSemanticEmbedder()
    options = {
        "source_path": source_path,
        "persist_directory": str(target_path),
        "collection_name": "migration_bge_384",
        "execute": True,
        "embedder": embedder,
    }

    first_report = migrate_json_to_chroma(**options)
    second_report = migrate_json_to_chroma(**options)

    assert first_report["migration_status"] == "validated"
    assert first_report["migrated_record_count"] == len(source_records)
    assert first_report["source"]["embedding_provider"] == LEGACY_PROVIDER
    assert first_report["source"]["embedding_dimension"] == LEGACY_HASH_DIMENSION
    assert first_report["target"]["embedding_provider"] == SEMANTIC_PROVIDER
    assert first_report["target"]["model_name"] == DEFAULT_MODEL_NAME
    assert first_report["target"]["embedding_dimension"] == SEMANTIC_DIMENSION
    assert first_report["target"]["collection_identity"] == {
        "collection_name": "migration_bge_384",
        "embedding_provider": SEMANTIC_PROVIDER,
        "embedding_model": DEFAULT_MODEL_NAME,
        "embedding_dimension": SEMANTIC_DIMENSION,
        "schema_version": 1,
        "distance_metric": "cosine",
    }
    assert first_report["validation"]["persistence_reopen_verified"] is True
    assert first_report["validation"]["source_records_validated"] is True
    assert second_report["migrated_record_count"] == len(source_records)
    assert len(embedder.embedded_texts) == len(source_records) * 2
    assert set(embedder.embedded_texts) == {
        record["text"] for record in source_records
    }
    assert _source_sha(source_path) == before_hash

    database = ChromaVectorDB(
        persist_directory=str(target_path),
        collection_name="migration_bge_384",
    )
    try:
        assert database.count() == len(source_records)
        manifest = database.validate_migration_manifest()
        assert manifest["migration_status"] == "validated"
        assert manifest["source"]["embedding_provider"] == LEGACY_PROVIDER
        assert manifest["source"]["embedding_dimension"] == LEGACY_HASH_DIMENSION
        assert manifest["source"]["embedding_model_metadata"] == {
            "status": "missing",
            "missing_record_count": len(source_records),
            "declared_models": [],
        }
        assert manifest["target"]["embedding_provider"] == SEMANTIC_PROVIDER
        assert manifest["target"]["embedding_model"] == DEFAULT_MODEL_NAME
        assert manifest["target"]["embedding_dimension"] == SEMANTIC_DIMENSION
        assert manifest["migration_timestamp"] == second_report["migration_timestamp"]
        assert all(
            len(record["vector"]) == 384
            and record["metadata"]["embedding_provider"] == SEMANTIC_PROVIDER
            and record["metadata"]["migration_source_provider"] == "hash_fallback"
            and record["metadata"]["migration_source_dimension"] == LEGACY_HASH_DIMENSION
            for record in database.documents
        )
    finally:
        database.close()


def test_model_initialization_failure_leaves_source_and_target_untouched(tmp_path):
    source_path = tmp_path / "qdrant_db.json"
    _write_source(source_path)
    target_path = tmp_path / "chroma"
    before_hash = _source_sha(source_path)

    with pytest.raises(RuntimeError, match="weights are not cached"):
        migrate_json_to_chroma(
            source_path=source_path,
            persist_directory=str(target_path),
            execute=True,
            embedder=FailedSemanticEmbedder(),
        )

    assert _source_sha(source_path) == before_hash
    assert not target_path.exists()


def test_failed_store_write_cannot_produce_a_validated_manifest(tmp_path, monkeypatch):
    source_path = tmp_path / "qdrant_db.json"
    _write_source(source_path)
    target_path = tmp_path / "chroma"
    before_hash = _source_sha(source_path)

    def fail_upsert(_store, _records):
        raise RuntimeError("simulated Chroma write failure")

    monkeypatch.setattr(ChromaVectorDB, "upsert_many", fail_upsert)
    with pytest.raises(RuntimeError, match="simulated Chroma write failure"):
        migrate_json_to_chroma(
            source_path=source_path,
            persist_directory=str(target_path),
            collection_name="failed_migration",
            execute=True,
            embedder=MockSemanticEmbedder(),
        )

    manifest_path = target_path / "migration_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["migration_status"] == "in_progress"
    assert manifest["migration_status"] != "validated"
    assert "completed_at" not in manifest
    assert _source_sha(source_path) == before_hash


def test_migration_rejects_invalid_semantic_dimension_and_non_unit_vectors(
    tmp_path,
):
    source_path = tmp_path / "qdrant_db.json"
    _write_source(source_path)

    with pytest.raises(ValueError, match="requires BAAI/bge-small-en-v1.5"):
        migrate_json_to_chroma(
            source_path=source_path,
            persist_directory=str(tmp_path / "wrong-dimension"),
            embedding_dimension=1024,
            execute=True,
            embedder=MockSemanticEmbedder(),
        )

    embedder = MockSemanticEmbedder()
    embedder.get_embeddings = lambda texts: [
        [0.0] * 384 for _text in texts
    ]
    with pytest.raises(RuntimeError, match="non-normalized"):
        migrate_json_to_chroma(
            source_path=source_path,
            persist_directory=str(tmp_path / "non-normalized"),
            execute=True,
            embedder=embedder,
        )
