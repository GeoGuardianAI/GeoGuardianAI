import hashlib
import json
import math
import re
from numbers import Real
from threading import RLock
from typing import Any, Dict, List, Optional


_TOKEN_PATTERN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)


def tokenize(text: str) -> List[str]:
    if not isinstance(text, str):
        raise TypeError("BM25 text must be a string.")
    return [match.group(0).casefold() for match in _TOKEN_PATTERN.finditer(text)]


def metadata_matches_filters(
    metadata: Dict[str, Any],
    filters: Optional[Dict[str, Any]],
) -> bool:
    if filters is None:
        return True
    if not isinstance(filters, dict):
        raise ValueError("filters must be a dictionary or None.")

    for key, value in filters.items():
        if value and value not in ("Any", "All"):
            if not isinstance(key, str) or not key:
                raise ValueError("filter keys must be non-empty strings.")
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError(f"filter '{key}' must have a scalar value.")
            if metadata.get(key) != value:
                return False
    return True


class BM25Index:
    """An in-memory BM25 index rebuilt from the vector store's persistent records."""

    def __init__(self) -> None:
        try:
            from rank_bm25 import BM25Okapi
        except ImportError as exc:
            raise RuntimeError(
                "BM25 retrieval requires the pinned rank-bm25 dependency."
            ) from exc

        self._bm25_type = BM25Okapi
        self._lock = RLock()
        self._signature: Optional[str] = None
        self._records: List[Dict[str, Any]] = []
        self._tokenized_records: List[List[str]] = []
        self._bm25 = None

    @property
    def size(self) -> int:
        return len(self._records)

    def refresh(self, documents: List[Dict[str, Any]]) -> bool:
        if not isinstance(documents, list):
            raise ValueError("documents must be a list.")

        normalized = []
        seen_ids = set()
        for index, document in enumerate(documents):
            if not isinstance(document, dict):
                raise ValueError(f"document at index {index} must be a dictionary.")
            record_id = document.get("id")
            text = document.get("text")
            metadata = document.get("metadata")
            if not isinstance(record_id, str) or not record_id.strip():
                raise ValueError(f"document ID at index {index} must be non-empty.")
            if record_id in seen_ids:
                raise ValueError(f"duplicate document ID '{record_id}' in BM25 corpus.")
            if not isinstance(text, str):
                raise ValueError(f"document text for '{record_id}' must be a string.")
            if not isinstance(metadata, dict):
                raise ValueError(f"metadata for '{record_id}' must be a dictionary.")
            seen_ids.add(record_id)
            normalized.append({
                "id": record_id,
                "text": text,
                "metadata": dict(metadata),
            })

        normalized.sort(key=lambda document: document["id"])
        signature_data = json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        signature = hashlib.sha256(signature_data.encode("utf-8")).hexdigest()

        with self._lock:
            if signature == self._signature:
                return False

            indexed_records = []
            tokenized_records = []
            for document in normalized:
                tokens = tokenize(document["text"])
                if tokens:
                    indexed_records.append(document)
                    tokenized_records.append(tokens)

            self._records = indexed_records
            self._tokenized_records = tokenized_records
            self._bm25 = (
                self._bm25_type(tokenized_records)
                if tokenized_records
                else None
            )
            self._signature = signature
            return True

    def search(
        self,
        query: str,
        top_k: int = 5,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        if not isinstance(query, str):
            raise ValueError("query must be a string.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if filters is not None and not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        with self._lock:
            if self._bm25 is None:
                return []

            has_active_filters = bool(filters) and any(
                value and value not in ("Any", "All")
                for value in filters.values()
            )
            if has_active_filters:
                selected = [
                    (document, tokens)
                    for document, tokens in zip(
                        self._records,
                        self._tokenized_records,
                    )
                    if metadata_matches_filters(document["metadata"], filters)
                ]
                if not selected:
                    return []
                records = [item[0] for item in selected]
                tokenized_records = [item[1] for item in selected]
                ranker = self._bm25_type(tokenized_records)
            else:
                records = self._records
                tokenized_records = self._tokenized_records
                ranker = self._bm25

            scores = ranker.get_scores(query_tokens)
            query_token_set = set(query_tokens)
            scored = []
            for document, tokens, score in zip(records, tokenized_records, scores):
                score_value = float(score)
                if (
                    not math.isfinite(score_value)
                    or not query_token_set.intersection(tokens)
                ):
                    continue
                scored.append((document, score_value))

            scored.sort(key=lambda item: (-item[1], item[0]["id"]))
            return [
                {
                    "id": document["id"],
                    "text": document["text"],
                    "metadata": dict(document["metadata"]),
                    "score": score,
                    "bm25_score": score,
                    "search_type": "keyword",
                    "retrieval_method": "bm25",
                }
                for document, score in scored[:top_k]
            ]


def reciprocal_rank_fusion(
    semantic_hits: List[Dict[str, Any]],
    bm25_hits: List[Dict[str, Any]],
    top_k: int = 5,
    rrf_k: int = 60,
    filters: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    if not isinstance(semantic_hits, list) or not isinstance(bm25_hits, list):
        raise ValueError("semantic_hits and bm25_hits must be lists.")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
        raise ValueError("top_k must be a positive integer.")
    if isinstance(rrf_k, bool) or not isinstance(rrf_k, int) or rrf_k <= 0:
        raise ValueError("rrf_k must be a positive integer.")
    if filters is not None and not isinstance(filters, dict):
        raise ValueError("filters must be a dictionary or None.")

    merged: Dict[str, Dict[str, Any]] = {}
    for method, hits in (("semantic", semantic_hits), ("bm25", bm25_hits)):
        seen_method_ids = set()
        for rank, hit in enumerate(hits, start=1):
            if not isinstance(hit, dict):
                continue
            record_id = hit.get("id")
            metadata = hit.get("metadata")
            text = hit.get("text")
            if (
                not isinstance(record_id, str)
                or not record_id.strip()
                or not isinstance(metadata, dict)
                or not isinstance(text, str)
                or not text.strip()
                or not metadata_matches_filters(metadata, filters)
                or record_id in seen_method_ids
            ):
                continue
            seen_method_ids.add(record_id)
            original_score = hit.get("score")
            if (
                isinstance(original_score, bool)
                or not isinstance(original_score, Real)
                or not math.isfinite(float(original_score))
            ):
                continue

            item = merged.get(record_id)
            if item is None:
                item = {
                    "id": record_id,
                    "text": text,
                    "metadata": dict(metadata),
                    "search_type": "hybrid",
                    "rrf_score": 0.0,
                    "ranking_provenance": [],
                    "retrieval_methods": [],
                }
                merged[record_id] = item

            item["rrf_score"] += 1.0 / (rrf_k + rank)
            item["ranking_provenance"].append({
                "method": method,
                "rank": rank,
                "score": float(original_score),
            })
            item["retrieval_methods"].append(method)
            item[f"{method}_rank"] = rank
            item[f"{method}_score"] = float(original_score)

    results = list(merged.values())
    for item in results:
        item["score"] = item.get("semantic_score", item.get("bm25_score"))
    results.sort(key=lambda item: (-item["rrf_score"], item["id"]))
    return results[:top_k]
