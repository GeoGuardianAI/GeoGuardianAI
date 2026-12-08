import os
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional, Protocol

import numpy as np


DEFAULT_CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
DEFAULT_RERANKING_CANDIDATE_LIMIT = 20
DEFAULT_RERANKING_BATCH_SIZE = 8
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class CrossEncoderUnavailableError(RuntimeError):
    """Raised when local Cross-Encoder loading or inference is unavailable."""


class RerankingService(Protocol):
    provider: str
    model_name: str
    candidate_limit: int

    def rerank(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        top_k: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        ...


def configured_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value.")


def _configured_positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer.") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _default_cache_directory() -> Path:
    configured = os.getenv("GEOGUARDIAN_CROSS_ENCODER_CACHE_DIR")
    if configured is None:
        configured = os.getenv("GEOGUARDIAN_EMBEDDING_CACHE_DIR")
    if configured is not None and configured.strip():
        path = Path(configured).expanduser()
    else:
        local_app_data = os.getenv("LOCALAPPDATA")
        if local_app_data:
            path = (
                Path(local_app_data)
                / "GeoGuardianAI"
                / "models"
                / "sentence-transformers"
            )
        else:
            path = Path.home() / ".cache" / "huggingface" / "hub"
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


class CrossEncoderReranker:
    """Lazily loads a local Sentence Transformers CrossEncoder for reranking."""

    provider = "sentence_transformers.CrossEncoder"

    def __init__(
        self,
        model_name: Optional[str] = None,
        cache_dir: Optional[str] = None,
        local_files_only: Optional[bool] = None,
        candidate_limit: Optional[int] = None,
        batch_size: Optional[int] = None,
    ):
        configured_model = model_name or os.getenv(
            "GEOGUARDIAN_CROSS_ENCODER_MODEL",
            DEFAULT_CROSS_ENCODER_MODEL,
        )
        if not isinstance(configured_model, str) or not configured_model.strip():
            raise ValueError("Cross-Encoder model name must be a non-empty string.")
        self.model_name = configured_model.strip()

        configured_cache = (
            Path(cache_dir).expanduser()
            if cache_dir is not None
            else _default_cache_directory()
        )
        if not configured_cache.is_absolute():
            configured_cache = PROJECT_ROOT / configured_cache
        self.cache_dir = configured_cache.resolve()

        self.local_files_only = (
            configured_bool("GEOGUARDIAN_CROSS_ENCODER_LOCAL_ONLY", True)
            if local_files_only is None
            else local_files_only
        )
        if not isinstance(self.local_files_only, bool):
            raise ValueError("local_files_only must be a boolean.")

        configured_candidate_limit = (
            _configured_positive_int(
                "GEOGUARDIAN_RERANKING_CANDIDATE_LIMIT",
                DEFAULT_RERANKING_CANDIDATE_LIMIT,
            )
            if candidate_limit is None
            else candidate_limit
        )
        if (
            isinstance(configured_candidate_limit, bool)
            or not isinstance(configured_candidate_limit, int)
            or configured_candidate_limit <= 0
        ):
            raise ValueError("candidate_limit must be a positive integer.")
        self.candidate_limit = configured_candidate_limit

        configured_batch_size = (
            _configured_positive_int(
                "GEOGUARDIAN_RERANKING_BATCH_SIZE",
                DEFAULT_RERANKING_BATCH_SIZE,
            )
            if batch_size is None
            else batch_size
        )
        if (
            isinstance(configured_batch_size, bool)
            or not isinstance(configured_batch_size, int)
            or configured_batch_size <= 0
        ):
            raise ValueError("batch_size must be a positive integer.")
        self.batch_size = configured_batch_size

        self._model = None
        self._load_lock = RLock()
        self._inference_lock = RLock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load_model(self):
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(
                    self.model_name,
                    cache_folder=str(self.cache_dir),
                    local_files_only=self.local_files_only,
                )
            except Exception as exc:
                raise CrossEncoderUnavailableError(
                    f"Cross-Encoder model '{self.model_name}' is unavailable from "
                    f"local cache '{self.cache_dir}' "
                    f"(local_files_only={self.local_files_only})."
                ) from exc
        return self._model

    def rerank(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        top_k: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        if not isinstance(query, str):
            raise ValueError("query must be a string.")
        if not isinstance(candidates, list):
            raise ValueError("candidates must be a list.")
        result_count = len(candidates) if top_k is None else top_k
        if (
            isinstance(result_count, bool)
            or not isinstance(result_count, int)
            or result_count <= 0
        ):
            raise ValueError("top_k must be a positive integer.")
        if not query.strip() or not candidates:
            return []

        selected = candidates[:self.candidate_limit]
        pairs = []
        for index, candidate in enumerate(selected):
            if not isinstance(candidate, dict):
                raise ValueError(f"candidate at index {index} must be a dictionary.")
            if not isinstance(candidate.get("id"), str) or not candidate["id"]:
                raise ValueError(f"candidate id at index {index} must be non-empty.")
            text = candidate.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"candidate text at index {index} must be non-empty.")
            pairs.append((query, text))

        model = self._load_model()
        try:
            with self._inference_lock:
                raw_scores = model.predict(
                    pairs,
                    batch_size=self.batch_size,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
            scores = np.asarray(raw_scores, dtype=np.float64).reshape(-1)
            if scores.size != len(selected) or not np.isfinite(scores).all():
                raise ValueError(
                    "Cross-Encoder returned an unexpected or non-finite score array."
                )
        except Exception as exc:
            raise CrossEncoderUnavailableError(
                f"Cross-Encoder model '{self.model_name}' failed to score candidates."
            ) from exc

        reranked = []
        for candidate, score in zip(selected, scores):
            item = dict(candidate)
            item["cross_encoder_score"] = float(score)
            item["cross_encoder_model"] = self.model_name
            item["reranking_provider"] = self.provider
            reranked.append(item)
        reranked.sort(
            key=lambda item: (
                -item["cross_encoder_score"],
                -float(item.get("rrf_score", 0.0)),
                item["id"],
            )
        )
        return reranked[:result_count]
