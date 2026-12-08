from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from ai.embedding_service.bge import (
    DEFAULT_MODEL_NAME,
    LEGACY_HASH_DIMENSION,
    LEGACY_HASH_MODEL,
    LEGACY_PROVIDER,
    SEMANTIC_DIMENSION,
    SEMANTIC_PROVIDER,
)
from ai.retrieval_service.bm25 import BM25Index, reciprocal_rank_fusion
from ai.retrieval_service.cross_encoder import (
    DEFAULT_CROSS_ENCODER_MODEL,
    DEFAULT_RERANKING_CANDIDATE_LIMIT,
    CrossEncoderReranker,
    CrossEncoderUnavailableError,
    RerankingService,
    configured_bool,
)
from ai.retrieval_service.legacy_ranker import (
    cosine_similarity,
    sparse_score,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PERSIST_DIRECTORY = "database/chroma_bge_small_384_v1"
DEFAULT_COLLECTION_NAME = "geoguardian_bge_small_384"
MIGRATION_MANIFEST_NAME = "migration_manifest.json"
COLLECTION_SCHEMA_VERSION = 1
logger = logging.getLogger(__name__)


class ChromaVectorStoreError(RuntimeError):
    """Raised when a persistent ChromaDB operation fails."""


class ChromaCollectionIdentityError(ChromaVectorStoreError):
    """Raised when a collection belongs to a different embedding identity."""


def resolve_persist_directory(directory: Optional[str] = None) -> Path:
    configured = (
        directory
        if directory is not None
        else os.getenv(
            "GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY",
            DEFAULT_PERSIST_DIRECTORY,
        )
    )
    if not isinstance(configured, (str, os.PathLike)) or not str(configured).strip():
        raise ValueError("ChromaDB persistence directory must not be empty.")
    path = Path(configured).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _configured_dimension(value: Optional[int] = None) -> int:
    if value is not None:
        dimension = value
    else:
        raw_dimension = os.getenv(
            "GEOGUARDIAN_EMBEDDING_DIMENSION",
            str(SEMANTIC_DIMENSION),
        )
        try:
            dimension = int(raw_dimension)
        except ValueError as exc:
            raise ValueError(
                "GEOGUARDIAN_EMBEDDING_DIMENSION must be a positive integer."
            ) from exc
    if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension <= 0:
        raise ValueError("embedding_dimension must be a positive integer.")
    return dimension


def _configured_positive_int(
    value: Optional[int],
    environment_name: str,
    default: int,
) -> int:
    if value is None:
        raw_value = os.getenv(environment_name, str(default))
        try:
            configured = int(raw_value)
        except ValueError as exc:
            raise ValueError(f"{environment_name} must be a positive integer.") from exc
    else:
        configured = value
    if isinstance(configured, bool) or not isinstance(configured, int) or configured <= 0:
        raise ValueError(f"{environment_name} must be a positive integer.")
    return configured


def _validate_metadata(metadata: Any) -> Dict[str, Any]:
    if not isinstance(metadata, dict):
        raise ValueError("metadata must be a dictionary.")

    validated = {}
    for key, value in metadata.items():
        if not isinstance(key, str) or not key:
            raise ValueError("metadata keys must be non-empty strings.")
        if value is None:
            if key == "page_number":
                continue
            raise ValueError(f"metadata value for '{key}' cannot be null in ChromaDB.")
        if isinstance(value, bool) or isinstance(value, (str, int)):
            validated[key] = value
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"metadata value for '{key}' must be finite.")
            validated[key] = value
        elif isinstance(value, list) and value and all(
            isinstance(item, (str, int, float, bool)) and item is not None
            for item in value
        ):
            if any(isinstance(item, float) and not math.isfinite(item) for item in value):
                raise ValueError(f"metadata values for '{key}' must be finite.")
            validated[key] = value
        else:
            raise ValueError(
                f"metadata value for '{key}' must be a ChromaDB-supported scalar "
                "or non-empty list of scalars."
            )

    page_number = metadata.get("page_number")
    if page_number is not None and (
        isinstance(page_number, bool)
        or not isinstance(page_number, int)
        or page_number <= 0
    ):
        raise ValueError("page_number must be a positive integer or None.")
    for key in ("chunk_index", "start_char", "end_char"):
        value = metadata.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ValueError(f"{key} must be a non-negative integer.")
    embedding_dimension = metadata.get("embedding_dimension")
    if embedding_dimension is not None and (
        isinstance(embedding_dimension, bool)
        or not isinstance(embedding_dimension, int)
        or embedding_dimension <= 0
    ):
        raise ValueError("embedding_dimension must be a positive integer.")
    if (
        metadata.get("start_char") is not None
        and metadata.get("end_char") is not None
        and metadata["end_char"] < metadata["start_char"]
    ):
        raise ValueError("end_char must be greater than or equal to start_char.")
    return validated


def _restore_metadata(metadata: Any) -> Dict[str, Any]:
    restored = dict(metadata) if isinstance(metadata, dict) else {}
    page_number = restored.get("page_number")
    if page_number is None:
        restored["page_number"] = None
        if "page_status" not in restored:
            source = (
                restored.get("source")
                or restored.get("source_file")
                or restored.get("filename")
                or restored.get("title")
            )
            restored["page_status"] = (
                "legacy_page_unknown"
                if isinstance(source, str) and source.casefold().endswith(".pdf")
                else "document_only"
            )
    else:
        restored.setdefault("page_status", "known")
    return restored


class ChromaVectorDB:
    """Persistent vector storage; callers supply all embeddings explicitly."""

    VECTOR_SIZE = SEMANTIC_DIMENSION
    storage_backend = "chromadb"

    def __init__(
        self,
        persist_directory: Optional[str] = None,
        collection_name: Optional[str] = None,
        embedding_model: Optional[str] = None,
        embedding_dimension: Optional[int] = None,
        candidate_count: Optional[int] = None,
        rrf_k: Optional[int] = None,
        reranking_enabled: Optional[bool] = None,
        reranker: Optional[RerankingService] = None,
    ):
        self.persist_directory = resolve_persist_directory(persist_directory)
        self.db_path = str(self.persist_directory)
        self.collection_name = collection_name or os.getenv(
            "GEOGUARDIAN_CHROMA_COLLECTION",
            DEFAULT_COLLECTION_NAME,
        )
        if not isinstance(self.collection_name, str) or not self.collection_name.strip():
            raise ValueError("collection_name must be a non-empty string.")
        self.collection_name = self.collection_name.strip()
        self.embedding_model = (
            embedding_model
            or os.getenv("GEOGUARDIAN_EMBEDDING_MODEL", DEFAULT_MODEL_NAME)
        ).strip()
        if not isinstance(self.embedding_model, str) or not self.embedding_model.strip():
            raise ValueError("embedding_model must be a non-empty string.")
        self.embedding_dimension = _configured_dimension(embedding_dimension)
        self.VECTOR_SIZE = self.embedding_dimension
        self.candidate_count = _configured_positive_int(
            candidate_count,
            "GEOGUARDIAN_HYBRID_CANDIDATE_COUNT",
            20,
        )
        self.rrf_k = _configured_positive_int(
            rrf_k,
            "GEOGUARDIAN_HYBRID_RRF_K",
            60,
        )
        self.bm25_index = BM25Index()
        self.reranking_enabled = (
            configured_bool("GEOGUARDIAN_RERANKING_ENABLED", False)
            if reranking_enabled is None
            else reranking_enabled
        )
        if not isinstance(self.reranking_enabled, bool):
            raise ValueError("reranking_enabled must be a boolean.")
        self.reranker = reranker
        if self.reranking_enabled:
            if self.reranker is None:
                self.reranker = CrossEncoderReranker()
            self.reranking_candidate_limit = self.reranker.candidate_limit
            self.reranking_model = self.reranker.model_name
        else:
            self.reranking_candidate_limit = DEFAULT_RERANKING_CANDIDATE_LIMIT
            self.reranking_model = os.getenv(
                "GEOGUARDIAN_CROSS_ENCODER_MODEL",
                DEFAULT_CROSS_ENCODER_MODEL,
            )
        self.identity = {
            "embedding_model": self.embedding_model.strip(),
            "embedding_dimension": self.embedding_dimension,
            "schema_version": COLLECTION_SCHEMA_VERSION,
            "distance_metric": "cosine",
        }
        self.migration_manifest_path = (
            self.persist_directory / MIGRATION_MANIFEST_NAME
        )

        try:
            import chromadb
            from chromadb.config import Settings
        except ImportError as exc:
            raise ChromaVectorStoreError(
                "ChromaDB is unavailable. Install the pinned backend requirements."
            ) from exc

        try:
            self.persist_directory.mkdir(parents=True, exist_ok=True)
            self.client = chromadb.PersistentClient(
                path=str(self.persist_directory),
                settings=Settings(anonymized_telemetry=False),
            )
            try:
                self.collection = self._open_collection()
            except Exception:
                self._close_client_after_initialization_failure()
                raise
            self._closed = False
        except ChromaVectorStoreError:
            raise
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to open persistent ChromaDB at "
                f"'{self.persist_directory}': {exc}"
            ) from exc

    def _close_client_after_initialization_failure(self) -> None:
        self.client._system.stop()
        from chromadb.api.shared_system_client import SharedSystemClient

        SharedSystemClient.clear_system_cache()

    def _open_collection(self):
        try:
            names = {
                item if isinstance(item, str) else getattr(item, "name", None)
                for item in self.client.list_collections()
            }
            if self.collection_name in names:
                collection = self.client.get_collection(
                    name=self.collection_name,
                    embedding_function=None,
                )
                existing_identity = collection.metadata or {}
                mismatches = {
                    key: (existing_identity.get(key), value)
                    for key, value in self.identity.items()
                    if existing_identity.get(key) != value
                }
                if mismatches:
                    raise ChromaCollectionIdentityError(
                        f"Collection '{self.collection_name}' identity does not match "
                        f"the configured embedding model/dimension: {mismatches}."
                    )
                return collection

            return self.client.create_collection(
                name=self.collection_name,
                metadata=self.identity,
                configuration={"hnsw": {"space": "cosine"}},
                embedding_function=None,
            )
        except ChromaCollectionIdentityError:
            raise
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to create or open ChromaDB collection "
                f"'{self.collection_name}': {exc}"
            ) from exc

    def _validate_vector(self, vector: Any, label: str = "vector") -> List[float]:
        if not isinstance(vector, (list, tuple, np.ndarray)):
            raise ValueError(
                f"{label} must be a sequence of {self.embedding_dimension} values."
            )
        try:
            values = np.asarray(vector, dtype=np.float64).reshape(-1)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{label} must contain numeric values.") from exc
        if values.size != self.embedding_dimension:
            raise ValueError(
                f"{label} must contain exactly {self.embedding_dimension} values."
            )
        if not np.isfinite(values).all():
            raise ValueError(f"{label} values must all be finite.")
        return values.tolist()

    def _where_clause(
        self,
        filters: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        if filters is None:
            return None
        if not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")
        conditions = []
        for key, value in filters.items():
            if value and value not in ("Any", "All"):
                if not isinstance(key, str) or not key:
                    raise ValueError("filter keys must be non-empty strings.")
                if not isinstance(value, (str, int, float, bool)):
                    raise ValueError(f"filter '{key}' must have a scalar value.")
                conditions.append({key: {"$eq": value}})
        if not conditions:
            return None
        if len(conditions) == 1:
            return conditions[0]
        return {"$and": conditions}

    def _get_ids(
        self,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        where = self._where_clause(filters)
        try:
            result = self.collection.get(
                where=where,
                include=[],
            )
            return list(result["ids"])
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to retrieve IDs from collection '{self.collection_name}': {exc}"
            ) from exc

    def get_ids(self, filters: Optional[Dict[str, Any]] = None) -> List[str]:
        return self._get_ids(filters)

    def get_documents(
        self,
        filters: Optional[Dict[str, Any]] = None,
        include_embeddings: bool = True,
    ) -> List[Dict[str, Any]]:
        if not isinstance(include_embeddings, bool):
            raise ValueError("include_embeddings must be a boolean.")
        where = self._where_clause(filters)
        include = ["documents", "metadatas"]
        if include_embeddings:
            include.append("embeddings")
        try:
            result = self.collection.get(where=where, include=include)
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to retrieve documents from collection "
                f"'{self.collection_name}': {exc}"
            ) from exc

        documents = []
        for index, record_id in enumerate(result["ids"]):
            item = {
                "id": record_id,
                "text": (result.get("documents") or [])[index],
                "metadata": _restore_metadata(
                    (result.get("metadatas") or [])[index] or {}
                ),
            }
            embeddings = result.get("embeddings")
            if embeddings is not None:
                item["vector"] = self._validate_vector(
                    embeddings[index],
                    f"stored vector for '{record_id}'",
                )
            documents.append(item)
        return documents

    @property
    def documents(self) -> List[Dict[str, Any]]:
        return self.get_documents(include_embeddings=True)

    def load_local_db(self) -> List[Dict[str, Any]]:
        """Compatibility method; ChromaDB reads live persistent state."""
        return self.documents

    def count(self) -> int:
        try:
            return int(self.collection.count())
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to count records in collection '{self.collection_name}': {exc}"
            ) from exc

    def upsert(
        self,
        doc_id: str,
        vector: List[float],
        text: str,
        metadata: Dict[str, Any],
    ) -> None:
        self.upsert_many([{
            "id": doc_id,
            "vector": vector,
            "text": text,
            "metadata": metadata,
        }])

    def upsert_many(self, documents: List[Dict[str, Any]]) -> None:
        if not isinstance(documents, list):
            raise ValueError("documents must be a list.")
        if not documents:
            return

        ids = []
        vectors = []
        texts = []
        metadatas = []
        seen_ids = set()
        for index, document in enumerate(documents):
            if not isinstance(document, dict):
                raise ValueError(f"document at index {index} must be a dictionary.")
            record_id = document.get("id")
            text = document.get("text")
            if not isinstance(record_id, str) or not record_id.strip():
                raise ValueError(f"document ID at index {index} must be non-empty.")
            if record_id in seen_ids:
                raise ValueError(f"duplicate document ID '{record_id}' in batch.")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"document text for '{record_id}' must be non-empty.")
            ids.append(record_id)
            seen_ids.add(record_id)
            vectors.append(
                self._validate_vector(document.get("vector"), f"vector for '{record_id}'")
            )
            texts.append(text)
            metadata = _validate_metadata(document.get("metadata"))
            if (
                "embedding_dimension" in metadata
                and metadata["embedding_dimension"] != self.embedding_dimension
            ):
                raise ValueError(
                    f"metadata embedding_dimension for '{record_id}' does not match "
                    f"collection dimension {self.embedding_dimension}."
                )
            if (
                "embedding_model" in metadata
                and metadata["embedding_model"] != self.embedding_model
            ):
                raise ValueError(
                    f"metadata embedding_model for '{record_id}' does not match "
                    "the collection model."
                )
            if (
                "embedding_provider" in metadata
                and metadata["embedding_provider"] != SEMANTIC_PROVIDER
            ):
                raise ValueError(
                    f"metadata embedding_provider for '{record_id}' is not "
                    f"{SEMANTIC_PROVIDER}."
                )
            metadatas.append(metadata)

        try:
            self.collection.upsert(
                ids=ids,
                embeddings=vectors,
                documents=texts,
                metadatas=metadatas,
            )
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to upsert {len(ids)} records into collection "
                f"'{self.collection_name}': {exc}"
            ) from exc

    def delete_by_ids(self, record_ids: List[str]) -> int:
        if not isinstance(record_ids, list) or any(
            not isinstance(record_id, str) for record_id in record_ids
        ):
            raise ValueError("record_ids must be a list of strings.")
        unique_ids = list(dict.fromkeys(record_ids))
        if not unique_ids:
            return 0
        existing_ids = set(self._get_ids())
        selected_ids = [record_id for record_id in unique_ids if record_id in existing_ids]
        if not selected_ids:
            return 0
        try:
            self.collection.delete(ids=selected_ids)
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to delete records from collection '{self.collection_name}': {exc}"
            ) from exc
        return len(selected_ids)

    def delete_by_document_id(self, document_id: str) -> int:
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("document_id must be a non-empty string.")
        ids = self._get_ids({"document_id": document_id})
        return self.delete_by_ids(ids)

    def delete_by_prefix(self, prefix: str) -> int:
        if not isinstance(prefix, str):
            raise ValueError("prefix must be a string.")
        ids = [record_id for record_id in self._get_ids() if record_id.startswith(prefix)]
        return self.delete_by_ids(ids)

    def clear(self) -> None:
        self.delete_by_ids(self._get_ids())

    def close(self) -> None:
        if getattr(self, "_closed", False):
            return
        try:
            self.client._system.stop()
            from chromadb.api.shared_system_client import SharedSystemClient

            SharedSystemClient.clear_system_cache()
            self._closed = True
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Unable to close ChromaDB collection '{self.collection_name}': {exc}"
            ) from exc

    def cosine_similarity(self, first: List[float], second: List[float]) -> float:
        return cosine_similarity(
            self._validate_vector(first, "first vector"),
            self._validate_vector(second, "second vector"),
        )

    @staticmethod
    def sparse_score(query: str, document_text: str) -> float:
        return sparse_score(query, document_text)

    def similarity_search(
        self,
        query_vector: List[float],
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        vector = self._validate_vector(query_vector, "query_vector")
        if filters is not None and not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")
        count = self.count()
        if count == 0:
            return []
        try:
            result = self.collection.query(
                query_embeddings=[vector],
                n_results=min(top_k, count),
                where=self._where_clause(filters),
                include=["distances", "documents", "metadatas"],
            )
        except Exception as exc:
            raise ChromaVectorStoreError(
                f"Similarity search failed for collection "
                f"'{self.collection_name}': {exc}"
            ) from exc

        hits = []
        ids = (result.get("ids") or [[]])[0]
        texts = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        for index, record_id in enumerate(ids):
            hits.append({
                "id": record_id,
                "text": texts[index],
                "metadata": _restore_metadata(metadatas[index] or {}),
                "score": round(1.0 - float(distances[index]), 4),
                "search_type": "vector",
            })
        return hits

    def search(
        self,
        query_vector: List[float],
        query_text: str,
        top_k: int = 5,
        mode: str = "hybrid",
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        if not isinstance(query_text, str):
            raise ValueError("query_text must be a string.")
        if filters is not None and not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if mode not in ("hybrid", "vector", "keyword"):
            raise ValueError("mode must be 'hybrid', 'vector', or 'keyword'.")
        if mode == "vector":
            return self.similarity_search(
                query_vector,
                top_k=top_k,
                filters=filters,
            )
        if not query_text.strip():
            return []

        self.bm25_index.refresh(self.get_documents(include_embeddings=False))
        if mode == "keyword":
            return self.bm25_index.search(query_text, top_k=top_k, filters=filters)

        fusion_top_k = (
            max(top_k, self.reranking_candidate_limit)
            if self.reranking_enabled
            else top_k
        )
        candidate_count = max(self.candidate_count, fusion_top_k)
        semantic_hits = self.similarity_search(
            query_vector,
            top_k=candidate_count,
            filters=filters,
        )
        bm25_hits = self.bm25_index.search(
            query_text,
            top_k=candidate_count,
            filters=filters,
        )
        rrf_hits = reciprocal_rank_fusion(
            semantic_hits,
            bm25_hits,
            top_k=fusion_top_k,
            rrf_k=self.rrf_k,
            filters=filters,
        )
        if not self.reranking_enabled:
            for hit in rrf_hits:
                hit["reranking_status"] = "disabled"
            return rrf_hits[:top_k]

        rerank_candidates = rrf_hits[:self.reranking_candidate_limit]
        reranker = self.reranker
        assert reranker is not None
        try:
            reranked = reranker.rerank(
                query_text,
                rerank_candidates,
                top_k=len(rerank_candidates),
            )
            if len(reranked) != len(rerank_candidates):
                raise CrossEncoderUnavailableError(
                    "Cross-Encoder returned an unexpected candidate count."
                )
        except CrossEncoderUnavailableError as exc:
            logger.warning("Cross-Encoder reranking unavailable: %s", exc)
            for hit in rrf_hits[:top_k]:
                hit["reranking_status"] = "unavailable"
                hit["reranking_provider"] = reranker.provider
                hit["cross_encoder_model"] = reranker.model_name
                hit["reranking_error"] = str(exc)
            return rrf_hits[:top_k]

        for hit in reranked:
            hit["reranking_status"] = "applied"
        unreranked = rrf_hits[len(rerank_candidates):]
        for hit in unreranked:
            hit["reranking_status"] = "not_reranked_candidate_limit"
            hit["reranking_provider"] = reranker.provider
            hit["cross_encoder_model"] = reranker.model_name
        return (reranked + unreranked)[:top_k]

    def validate_migration_manifest(self) -> Dict[str, Any]:
        try:
            with self.migration_manifest_path.open("r", encoding="utf-8") as source:
                manifest = json.load(source)
        except FileNotFoundError as exc:
            raise ChromaVectorStoreError(
                f"Semantic activation is blocked: migration manifest "
                f"'{self.migration_manifest_path}' is missing."
            ) from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise ChromaVectorStoreError(
                f"Semantic activation is blocked: migration manifest is invalid: {exc}"
            ) from exc

        if not isinstance(manifest, dict):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration manifest must be an object."
            )
        target = manifest.get("target")
        expected_collection_identity = {
            "collection_name": self.collection_name,
            "embedding_provider": SEMANTIC_PROVIDER,
            "embedding_model": self.embedding_model,
            "embedding_dimension": self.embedding_dimension,
            "schema_version": COLLECTION_SCHEMA_VERSION,
            "distance_metric": "cosine",
        }
        if (
            manifest.get("migration_status") != "validated"
            or not isinstance(target, dict)
            or target.get("embedding_provider") != SEMANTIC_PROVIDER
            or target.get("collection_name") != self.collection_name
            or target.get("embedding_model") != self.embedding_model
            or target.get("model_name") != self.embedding_model
            or target.get("embedding_dimension") != self.embedding_dimension
            or target.get("collection_identity") != expected_collection_identity
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration manifest identity does "
                "not match the configured Chroma collection."
            )
        source = manifest.get("source")
        source_model_metadata = (
            source.get("embedding_model_metadata")
            if isinstance(source, dict)
            else None
        )
        source_record_count = (
            source.get("record_count") if isinstance(source, dict) else None
        )
        missing_model_count = (
            source_model_metadata.get("missing_record_count")
            if isinstance(source_model_metadata, dict)
            else None
        )
        declared_models = (
            source_model_metadata.get("declared_models")
            if isinstance(source_model_metadata, dict)
            else None
        )
        dimension_metadata_missing_count = (
            source.get("dimension_metadata_missing_record_count")
            if isinstance(source, dict)
            else None
        )
        expected_model_metadata_status = (
            "missing"
            if isinstance(missing_model_count, int)
            and missing_model_count == source_record_count
            else "partially_missing"
            if isinstance(missing_model_count, int) and missing_model_count > 0
            else "declared"
        )
        migration_timestamp = manifest.get("migration_timestamp")
        try:
            parsed_timestamp = datetime.fromisoformat(
                migration_timestamp.replace("Z", "+00:00")
            )
        except (AttributeError, TypeError, ValueError):
            parsed_timestamp = None
        if (
            not isinstance(source, dict)
            or source.get("embedding_provider") != LEGACY_PROVIDER
            or source.get("embedding_dimension") != LEGACY_HASH_DIMENSION
            or not isinstance(source_record_count, int)
            or isinstance(source_record_count, bool)
            or source_record_count <= 0
            or not isinstance(source_model_metadata, dict)
            or source_model_metadata.get("status") != expected_model_metadata_status
            or not isinstance(missing_model_count, int)
            or isinstance(missing_model_count, bool)
            or missing_model_count < 0
            or missing_model_count > source_record_count
            or not isinstance(declared_models, list)
            or any(model != LEGACY_HASH_MODEL for model in declared_models)
            or (
                source_record_count - missing_model_count > 0
                and LEGACY_HASH_MODEL not in declared_models
            )
            or (
                source_record_count - missing_model_count == 0
                and declared_models
            )
            or not isinstance(dimension_metadata_missing_count, int)
            or isinstance(dimension_metadata_missing_count, bool)
            or dimension_metadata_missing_count < 0
            or dimension_metadata_missing_count > source_record_count
            or parsed_timestamp is None
            or parsed_timestamp.tzinfo is None
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration source identity, "
                "legacy model metadata, or timestamp is invalid."
            )
        validation = manifest.get("validation")
        if (
            not isinstance(validation, dict)
            or validation.get("source_records_validated") is not True
            or validation.get("chunk_ids_valid") is not True
            or validation.get("document_ids_match_chunk_prefix") is not True
            or validation.get("source_embedding_identity_valid") is not True
            or validation.get("persistence_reopen_verified") is not True
            or validation.get("source_vectors_reused") is not False
            or validation.get("stored_ids_match_source") is not True
            or validation.get("stored_count_matches_source") is not True
            or validation.get("all_stored_dimensions_match") is not True
            or validation.get("all_stored_embedding_identities_match") is not True
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration validation details are "
                "incomplete or indicate source vectors were reused."
            )
        if (
            not isinstance(source.get("path"), str)
            or not isinstance(source.get("sha256"), str)
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration source fingerprint is missing."
            )
        try:
            source_hash = hashlib.sha256(
                Path(source["path"]).read_bytes()
            ).hexdigest()
        except OSError as exc:
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: original JSON rollback source "
                f"cannot be verified: {exc}"
            ) from exc
        if source_hash != source["sha256"]:
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: original JSON source changed after "
                "the validated migration."
            )

        expected_ids = manifest.get("record_ids")
        if not isinstance(expected_ids, list) or any(
            not isinstance(record_id, str) for record_id in expected_ids
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: migration manifest has invalid record IDs."
            )
        stored_documents = self.documents
        stored_ids = {document["id"] for document in stored_documents}
        if (
            stored_ids != set(expected_ids)
            or len(stored_documents) != source_record_count
        ):
            raise ChromaVectorStoreError(
                "Semantic activation is blocked: Chroma collection IDs or count do "
                "not match the validated migration manifest."
            )
        for document in stored_documents:
            metadata = document["metadata"]
            if (
                metadata.get("embedding_provider") != "sentence_transformers"
                or metadata.get("embedding_model") != self.embedding_model
                or metadata.get("embedding_dimension") != self.embedding_dimension
                or metadata.get("migration_source_provider") != LEGACY_PROVIDER
                or metadata.get("migration_source_dimension") != LEGACY_HASH_DIMENSION
                or metadata.get("migration_source_model_metadata_status")
                not in {"missing", "declared"}
                or not isinstance(
                    metadata.get("migration_source_dimension_metadata_missing"),
                    bool,
                )
                or (
                    metadata.get("migration_source_model_metadata_status")
                    == "declared"
                    and metadata.get("migration_source_model") != LEGACY_HASH_MODEL
                )
                or (
                    metadata.get("migration_source_model_metadata_status")
                    == "missing"
                    and "migration_source_model" in metadata
                )
            ):
                raise ChromaVectorStoreError(
                    f"Semantic activation is blocked: record '{document['id']}' "
                    "has inconsistent embedding metadata."
                )
        return manifest
