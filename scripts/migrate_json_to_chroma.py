from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ai.embedding_service.bge import (
    DEFAULT_MODEL_NAME,
    LEGACY_HASH_DIMENSION,
    LEGACY_HASH_MODEL,
    LEGACY_PROVIDER,
    SEMANTIC_DIMENSION,
    SEMANTIC_PROVIDER,
    BGEEmbeddingModel,
)
from ai.vector_service.chroma import (
    COLLECTION_SCHEMA_VERSION,
    DEFAULT_COLLECTION_NAME,
    DEFAULT_PERSIST_DIRECTORY,
    ChromaVectorDB,
    resolve_persist_directory,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_INDEX = PROJECT_ROOT / "database" / "qdrant_db.json"


def _validate_source_record(record: Any, index: int) -> Dict[str, Any]:
    if not isinstance(record, dict):
        raise ValueError(f"record at index {index} must be an object.")
    record_id = record.get("id")
    if (
        not isinstance(record_id, str)
        or not record_id.strip()
        or record_id != record_id.strip()
    ):
        raise ValueError(f"record ID at index {index} must be a non-empty string.")
    document_id_prefix, separator, raw_chunk_number = record_id.rpartition("_chunk_")
    if (
        not separator
        or not document_id_prefix
        or not raw_chunk_number
        or not raw_chunk_number.isascii()
        or not raw_chunk_number.isdecimal()
        or (len(raw_chunk_number) > 1 and raw_chunk_number.startswith("0"))
    ):
        raise ValueError(
            f"record ID at index {index} must follow "
            "'<document_id>_chunk_<non-negative integer>'."
        )
    chunk_number = int(raw_chunk_number)
    text = record.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"record text at index {index} must be a non-empty string.")
    metadata = record.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError(f"record metadata at index {index} must be an object.")
    try:
        json.dumps(metadata, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"record metadata at index {index} must contain JSON-safe values."
        ) from exc

    document_id = metadata.get("document_id")
    if (
        not isinstance(document_id, str)
        or not document_id.strip()
        or document_id != document_id.strip()
    ):
        raise ValueError(
            f"record metadata document_id at index {index} must be a non-empty string."
        )
    if document_id_prefix != document_id:
        raise ValueError(
            f"record ID at index {index} has document ID prefix "
            f"'{document_id_prefix}' that does not match metadata.document_id "
            f"'{document_id}'."
        )

    provider = metadata.get("embedding_provider")
    if provider != LEGACY_PROVIDER:
        raise ValueError(
            f"record embedding_provider at index {index} must be "
            f"'{LEGACY_PROVIDER}', got {provider!r}."
        )

    if "embedding_model" not in metadata or metadata["embedding_model"] is None:
        source_model = None
        source_model_metadata_status = "missing"
    else:
        source_model = metadata["embedding_model"]
        if not isinstance(source_model, str) or not source_model.strip():
            raise ValueError(
                f"record embedding_model at index {index} must be a non-empty "
                "string when present."
            )
        if source_model.strip() != LEGACY_HASH_MODEL:
            raise ValueError(
                f"record embedding_model at index {index} must identify the "
                f"legacy hash model '{LEGACY_HASH_MODEL}', got {source_model!r}."
            )
        source_model = source_model.strip()
        source_model_metadata_status = "declared"

    vector = record.get("vector")
    if not isinstance(vector, (list, tuple)) or not vector:
        raise ValueError(f"record vector at index {index} must be a non-empty list.")
    if len(vector) != LEGACY_HASH_DIMENSION:
        raise ValueError(
            f"record vector at index {index} must contain exactly "
            f"{LEGACY_HASH_DIMENSION} values for the declared legacy provider."
        )

    declared_dimension = metadata.get("embedding_dimension")
    if declared_dimension is None:
        dimension_metadata_missing = True
    else:
        if (
            isinstance(declared_dimension, bool)
            or not isinstance(declared_dimension, int)
        ):
            raise ValueError(
                f"record embedding_dimension at index {index} must be an integer "
                "when present."
            )
        if declared_dimension != len(vector):
            raise ValueError(
                f"record embedding_dimension at index {index} does not match "
                "the stored vector length."
            )
        dimension_metadata_missing = False

    validated_vector = []
    for vector_index, value in enumerate(vector):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"record vector at index {index}, position {vector_index} "
                "must be numeric."
            )
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(
                f"record vector at index {index}, position {vector_index} "
                "must be finite."
            )
        validated_vector.append(number)

    return {
        "id": record_id,
        "document_id": document_id,
        "chunk_number": chunk_number,
        "text": text,
        "metadata": dict(metadata),
        "vector": validated_vector,
        "source_provider": provider,
        "source_model": source_model,
        "source_model_metadata_status": source_model_metadata_status,
        "source_dimension_metadata_missing": dimension_metadata_missing,
    }


def load_and_validate_source(source_path: str | Path) -> Dict[str, Any]:
    path = Path(source_path).expanduser().resolve()
    try:
        source_bytes = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"Unable to read source index '{path}': {exc}") from exc
    try:
        records = json.loads(source_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Source index '{path}' is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(records, list):
        raise ValueError("Source index root must be a list of chunk records.")

    validated = []
    seen_ids = set()
    dimensions = set()
    providers = set()
    for index, record in enumerate(records):
        item = _validate_source_record(record, index)
        if item["id"] in seen_ids:
            raise ValueError(f"Duplicate source record ID '{item['id']}'.")
        seen_ids.add(item["id"])
        dimensions.add(len(item["vector"]))
        providers.add(item["source_provider"])
        validated.append(item)

    if len(dimensions) > 1:
        raise ValueError(
            f"Source index contains inconsistent vector dimensions: "
            f"{sorted(dimensions)}."
        )
    if len(providers) > 1:
        raise ValueError(
            f"Source index contains mixed embedding providers: {sorted(providers)}."
        )
    source_provider = next(iter(providers)) if providers else None
    source_dimension = next(iter(dimensions)) if dimensions else None
    missing_model_metadata_count = sum(
        item["source_model_metadata_status"] == "missing" for item in validated
    )
    declared_models = sorted({
        item["source_model"]
        for item in validated
        if item["source_model"] is not None
    })
    if not validated:
        model_metadata_status = "not_applicable"
    elif missing_model_metadata_count == len(validated):
        model_metadata_status = "missing"
    elif missing_model_metadata_count:
        model_metadata_status = "partially_missing"
    else:
        model_metadata_status = "declared"

    return {
        "path": str(path),
        "sha256": hashlib.sha256(source_bytes).hexdigest(),
        "records": validated,
        "record_count": len(validated),
        "source_providers": sorted(providers),
        "source_dimensions": sorted(dimensions),
        "source_provider": source_provider,
        "source_dimension": source_dimension,
        "source_embedding_model_metadata": {
            "status": model_metadata_status,
            "missing_record_count": missing_model_metadata_count,
            "declared_models": declared_models,
        },
        "source_dimension_metadata_missing_record_count": sum(
            item["source_dimension_metadata_missing"] for item in validated
        ),
    }


def _write_manifest(path: Path, manifest: Dict[str, Any]) -> None:
    temporary_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as destination:
            temporary_path = Path(destination.name)
            json.dump(
                manifest,
                destination,
                ensure_ascii=False,
                allow_nan=False,
                indent=2,
            )
            destination.flush()
            os.fsync(destination.fileno())
        os.replace(temporary_path, path)
    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Unable to write migration manifest '{path}': {exc}") from exc
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def migrate_json_to_chroma(
    source_path: str | Path = DEFAULT_SOURCE_INDEX,
    persist_directory: Optional[str] = None,
    collection_name: Optional[str] = None,
    model_name: str = DEFAULT_MODEL_NAME,
    embedding_dimension: int = SEMANTIC_DIMENSION,
    execute: bool = False,
    embedder: Optional[Any] = None,
    store_factory: Callable[..., ChromaVectorDB] = ChromaVectorDB,
) -> Dict[str, Any]:
    source = load_and_validate_source(source_path)
    if model_name != DEFAULT_MODEL_NAME or embedding_dimension != SEMANTIC_DIMENSION:
        raise ValueError(
            f"Migration requires {DEFAULT_MODEL_NAME} with "
            f"{SEMANTIC_DIMENSION} dimensions."
        )
    collection = collection_name or os.getenv(
        "GEOGUARDIAN_CHROMA_COLLECTION",
        DEFAULT_COLLECTION_NAME,
    )
    target_directory = persist_directory or os.getenv(
        "GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY",
        DEFAULT_PERSIST_DIRECTORY,
    )
    resolved_target_directory = resolve_persist_directory(target_directory)
    migration_timestamp = datetime.now(timezone.utc).isoformat()
    report: Dict[str, Any] = {
        "mode": "execute" if execute else "dry_run",
        "migration_status": "validated_source_only" if not execute else "pending",
        "migration_timestamp": migration_timestamp,
        "source": {
            "path": source["path"],
            "sha256": source["sha256"],
            "record_count": source["record_count"],
            "embedding_provider": source["source_provider"],
            "embedding_dimension": source["source_dimension"],
            "embedding_providers": source["source_providers"],
            "embedding_dimensions": source["source_dimensions"],
            "embedding_model_metadata": source["source_embedding_model_metadata"],
            "dimension_metadata_missing_record_count": (
                source["source_dimension_metadata_missing_record_count"]
            ),
        },
        "target": {
            "persist_directory": str(resolved_target_directory),
            "collection_name": collection,
            "embedding_provider": SEMANTIC_PROVIDER,
            "embedding_model": model_name,
            "model_name": model_name,
            "embedding_dimension": embedding_dimension,
            "collection_identity": {
                "collection_name": collection,
                "embedding_provider": SEMANTIC_PROVIDER,
                "embedding_model": model_name,
                "embedding_dimension": embedding_dimension,
                "schema_version": COLLECTION_SCHEMA_VERSION,
                "distance_metric": "cosine",
            },
        },
        "validation": {
            "ids_unique": True,
            "chunk_ids_valid": True,
            "document_ids_match_chunk_prefix": True,
            "text_and_metadata_valid": True,
            "source_dimensions_consistent": True,
            "source_providers_consistent": True,
            "source_embedding_identity_valid": True,
            "source_vectors_reused": False,
        },
    }
    if not execute:
        report["model_initialization"] = "not_attempted_during_dry_run"
        report["migrated_record_count"] = 0
        return report

    if not source["records"]:
        raise ValueError("Cannot execute a semantic migration from an empty source index.")
    active_embedder = embedder or BGEEmbeddingModel(
        provider=SEMANTIC_PROVIDER,
        model_name=model_name,
    )
    active_embedder.initialize()
    if (
        getattr(active_embedder, "provider", None) != SEMANTIC_PROVIDER
        or getattr(active_embedder, "embedding_model", None) != model_name
        or getattr(active_embedder, "embedding_dimension", None) != embedding_dimension
    ):
        raise RuntimeError(
            "Migration requires a successfully initialized BGE-small semantic "
            "embedder with the configured model and dimension."
        )

    texts = [record["text"] for record in source["records"]]
    vectors = active_embedder.get_embeddings(texts)
    if len(vectors) != len(texts):
        raise RuntimeError("Embedding model returned an unexpected number of vectors.")
    for index, vector in enumerate(vectors):
        if len(vector) != embedding_dimension or any(
            not math.isfinite(float(value)) for value in vector
        ):
            raise RuntimeError(
                f"Semantic model returned an invalid vector for source record {index}."
            )
        vector_norm = math.sqrt(sum(float(value) ** 2 for value in vector))
        if not math.isclose(vector_norm, 1.0, rel_tol=1e-3, abs_tol=1e-3):
            raise RuntimeError(
                f"Semantic model returned a non-normalized vector for source record {index}."
            )

    store = store_factory(
        persist_directory=str(resolved_target_directory),
        collection_name=collection,
        embedding_model=model_name,
        embedding_dimension=embedding_dimension,
    )
    manifest_path = store.migration_manifest_path
    source_ids = [record["id"] for record in source["records"]]
    try:
        existing_ids = set(store.get_ids())
        unexpected_ids = existing_ids.difference(source_ids)
        if unexpected_ids:
            raise RuntimeError(
                "Target collection contains IDs absent from the source index; "
                "refusing to alter a collection that may contain unrelated records: "
                f"{sorted(unexpected_ids)[:10]}."
            )

        report["model_initialization"] = "verified"
        report["migration_status"] = "in_progress"
        report["record_ids"] = sorted(source_ids)
        report["started_at"] = migration_timestamp
        _write_manifest(manifest_path, report)

        chroma_records = []
        for record, vector in zip(source["records"], vectors):
            metadata = dict(record["metadata"])
            metadata.update({
                "embedding_provider": SEMANTIC_PROVIDER,
                "embedding_model": model_name,
                "embedding_dimension": embedding_dimension,
                "storage_backend": "chromadb",
                "migration_source_provider": record["source_provider"],
                "migration_source_dimension": len(record["vector"]),
                "migration_source_model_metadata_status": (
                    record["source_model_metadata_status"]
                ),
                "migration_source_dimension_metadata_missing": (
                    record["source_dimension_metadata_missing"]
                ),
            })
            if record["source_model"] is not None:
                metadata["migration_source_model"] = record["source_model"]
            chroma_records.append({
                "id": record["id"],
                "text": record["text"],
                "metadata": metadata,
                "vector": vector,
            })

        store.upsert_many(chroma_records)
        stored_records = store.documents
        stored_ids = {record["id"] for record in stored_records}
        if stored_ids != set(source_ids) or len(stored_records) != len(source_ids):
            raise RuntimeError(
                "Post-migration validation failed: stored record count or IDs differ "
                "from the source index."
            )
        for record in stored_records:
            metadata = record["metadata"]
            if (
                len(record["vector"]) != embedding_dimension
                or metadata.get("embedding_provider") != SEMANTIC_PROVIDER
                or metadata.get("embedding_model") != model_name
                or metadata.get("embedding_dimension") != embedding_dimension
            ):
                raise RuntimeError(
                    f"Post-migration validation failed for record '{record['id']}'."
                )
    finally:
        store.close()

    reopened_store = store_factory(
        persist_directory=str(resolved_target_directory),
        collection_name=collection,
        embedding_model=model_name,
        embedding_dimension=embedding_dimension,
    )
    try:
        reopened_records = reopened_store.documents
        reopened_ids = {record["id"] for record in reopened_records}
        if reopened_ids != set(source_ids) or len(reopened_records) != len(source_ids):
            raise RuntimeError(
                "Persistence validation failed: reopening ChromaDB returned "
                "different IDs or record counts."
            )
        for record in reopened_records:
            metadata = record["metadata"]
            if (
                len(record["vector"]) != embedding_dimension
                or metadata.get("embedding_provider") != SEMANTIC_PROVIDER
                or metadata.get("embedding_model") != model_name
                or metadata.get("embedding_dimension") != embedding_dimension
            ):
                raise RuntimeError(
                    f"Persistence validation failed for record '{record['id']}'."
                )
    finally:
        reopened_store.close()

    report.update({
        "migration_status": "validated",
        "migrated_record_count": len(stored_records),
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "validation": {
            **report["validation"],
            "source_records_validated": True,
            "stored_ids_match_source": True,
            "stored_count_matches_source": True,
            "all_stored_dimensions_match": True,
            "all_stored_embedding_identities_match": True,
            "persistence_reopen_verified": True,
        },
    })
    _write_manifest(manifest_path, report)
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate the legacy JSON index or explicitly re-embed it into a "
            "versioned persistent ChromaDB collection."
        )
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the source only; this is the default and does not create ChromaDB.",
    )
    mode.add_argument(
        "--execute",
        action="store_true",
        help="Require cached BGE-small inference and write to the ChromaDB target.",
    )
    parser.add_argument("--source", default=str(DEFAULT_SOURCE_INDEX))
    parser.add_argument(
        "--persist-directory",
        default=os.getenv(
            "GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY",
            DEFAULT_PERSIST_DIRECTORY,
        ),
    )
    parser.add_argument(
        "--collection",
        default=os.getenv("GEOGUARDIAN_CHROMA_COLLECTION", DEFAULT_COLLECTION_NAME),
    )
    parser.add_argument(
        "--model",
        default=os.getenv("GEOGUARDIAN_EMBEDDING_MODEL", DEFAULT_MODEL_NAME),
    )
    parser.add_argument(
        "--dimension",
        type=int,
        default=int(os.getenv("GEOGUARDIAN_EMBEDDING_DIMENSION", SEMANTIC_DIMENSION)),
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    arguments = _build_parser().parse_args(argv)
    try:
        report = migrate_json_to_chroma(
            source_path=arguments.source,
            persist_directory=arguments.persist_directory,
            collection_name=arguments.collection,
            model_name=arguments.model,
            embedding_dimension=arguments.dimension,
            execute=arguments.execute,
        )
    except Exception as exc:
        print(f"Migration failed safely: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
