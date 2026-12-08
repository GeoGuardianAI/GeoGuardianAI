import hashlib
import math
import os
from pathlib import Path
from threading import RLock
from typing import List, Optional

import numpy as np


DEFAULT_MODEL_NAME = "BAAI/bge-small-en-v1.5"
SEMANTIC_DIMENSION = 384
LEGACY_HASH_DIMENSION = 1024
SEMANTIC_PROVIDER = "sentence_transformers"
LEGACY_PROVIDER = "hash_fallback"
LEGACY_HASH_MODEL = "legacy_hash_v1"


class EmbeddingModelUnavailableError(RuntimeError):
    """Raised when an explicitly selected semantic embedding model is unavailable."""


class EmbeddingStoreCompatibilityError(RuntimeError):
    """Raised when configured embeddings cannot fit the active vector store."""


def _environment_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value.")


def _default_cache_directory() -> Path:
    configured_directory = os.getenv("GEOGUARDIAN_EMBEDDING_CACHE_DIR")
    if configured_directory is not None and configured_directory.strip():
        return Path(configured_directory).expanduser()

    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "GeoGuardianAI" / "models" / "sentence-transformers"
    return Path.home() / ".cache" / "huggingface" / "hub"


class BGEEmbeddingModel:
    def __init__(
        self,
        provider: Optional[str] = None,
        model_name: Optional[str] = None,
        cache_dir: Optional[str] = None,
        local_files_only: Optional[bool] = None,
        batch_size: Optional[int] = None,
    ):
        configured_provider = provider or os.getenv(
            "GEOGUARDIAN_EMBEDDING_PROVIDER",
            LEGACY_PROVIDER,
        )
        if configured_provider not in {SEMANTIC_PROVIDER, LEGACY_PROVIDER}:
            raise ValueError(
                "Embedding provider must be 'sentence_transformers' or 'hash_fallback'."
            )

        configured_model = model_name or os.getenv(
            "GEOGUARDIAN_EMBEDDING_MODEL",
            DEFAULT_MODEL_NAME,
        )
        if not isinstance(configured_model, str) or not configured_model.strip():
            raise ValueError("Embedding model name must be a non-empty string.")

        if cache_dir is None:
            configured_cache = _default_cache_directory()
        else:
            configured_cache = Path(cache_dir).expanduser()

        configured_local_only = (
            _environment_bool("GEOGUARDIAN_EMBEDDING_LOCAL_ONLY", True)
            if local_files_only is None
            else local_files_only
        )
        if not isinstance(configured_local_only, bool):
            raise ValueError("local_files_only must be a boolean.")

        if batch_size is None:
            raw_batch_size = os.getenv("GEOGUARDIAN_EMBEDDING_BATCH_SIZE", "32")
            try:
                configured_batch_size = int(raw_batch_size)
            except ValueError as exc:
                raise ValueError(
                    "GEOGUARDIAN_EMBEDDING_BATCH_SIZE must be a positive integer."
                ) from exc
        else:
            configured_batch_size = batch_size
        if (
            isinstance(configured_batch_size, bool)
            or not isinstance(configured_batch_size, int)
            or configured_batch_size <= 0
        ):
            raise ValueError("batch_size must be a positive integer.")

        self.configured_provider = configured_provider
        self.model_name = configured_model.strip()
        self.cache_dir = configured_cache
        self.local_files_only = configured_local_only
        self.batch_size = configured_batch_size
        self.model = None
        self.initialized = False
        self.provider = (
            LEGACY_PROVIDER
            if configured_provider == LEGACY_PROVIDER
            else "uninitialized"
        )
        self.initialization_error: Optional[Exception] = None
        self._initialization_lock = RLock()
        self._inference_lock = RLock()

    @property
    def embedding_dimension(self) -> int:
        if self.configured_provider == SEMANTIC_PROVIDER:
            return SEMANTIC_DIMENSION
        return LEGACY_HASH_DIMENSION

    @property
    def embedding_model(self) -> str:
        if self.configured_provider == SEMANTIC_PROVIDER:
            return self.model_name
        return LEGACY_HASH_MODEL

    def _unavailable_error(self) -> EmbeddingModelUnavailableError:
        failure_reason = (
            f" Initialization failed with {type(self.initialization_error).__name__}: "
            f"({self.initialization_error})"
            if self.initialization_error is not None
            else ""
        )
        return EmbeddingModelUnavailableError(
            f"Sentence Transformers model '{self.model_name}' could not be loaded "
            f"from cache '{self.cache_dir}'.{failure_reason} Check that the pinned "
            "Sentence Transformers dependencies are installed and that the model "
            "files are cached. Download it explicitly with "
            "`python -m scripts.download_embedding_model --download`, or set "
            "GEOGUARDIAN_EMBEDDING_LOCAL_ONLY=false when intentionally allowing "
            "network access. No hash embeddings were generated."
        )

    def initialize(self) -> None:
        if self.initialized:
            if self.provider == "unavailable":
                raise self._unavailable_error() from self.initialization_error
            return

        with self._initialization_lock:
            if self.initialized:
                if self.provider == "unavailable":
                    raise self._unavailable_error() from self.initialization_error
                return

            if self.configured_provider == LEGACY_PROVIDER:
                self.provider = LEGACY_PROVIDER
                self.initialized = True
                return

            try:
                from sentence_transformers import SentenceTransformer

                self.model = SentenceTransformer(
                    self.model_name,
                    cache_folder=str(self.cache_dir),
                    local_files_only=self.local_files_only,
                )
                get_dimension = getattr(
                    self.model,
                    "get_sentence_embedding_dimension",
                    None,
                )
                if callable(get_dimension):
                    model_dimension = get_dimension()
                    if model_dimension != SEMANTIC_DIMENSION:
                        raise ValueError(
                            f"Expected a {SEMANTIC_DIMENSION}-dimensional model, "
                            f"got {model_dimension!r}."
                        )
                self.provider = SEMANTIC_PROVIDER
                self.initialized = True
            except Exception as exc:
                self.model = None
                self.provider = "unavailable"
                self.initialization_error = exc
                self.initialized = True
                raise self._unavailable_error() from exc

    @staticmethod
    def _normalize_vector(values, expected_dimension: int) -> List[float]:
        try:
            vector = np.asarray(values, dtype=np.float64).reshape(-1)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Embedding must contain numeric values.") from exc

        if vector.size != expected_dimension:
            raise ValueError(
                f"Embedding must contain exactly {expected_dimension} values."
            )
        if not np.isfinite(vector).all():
            raise ValueError("Embedding values must all be finite.")

        norm = float(np.linalg.norm(vector))
        if not math.isfinite(norm) or norm == 0:
            raise ValueError("Embedding must have a finite, non-zero norm.")
        return (vector / norm).tolist()

    @staticmethod
    def _hash_embedding(text: str) -> List[float]:
        vector = np.zeros(LEGACY_HASH_DIMENSION)
        words = [
            word.strip(".,!?;:()[]\"'")
            for word in text.lower().split()
            if len(word) > 2
        ]

        if not words:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            for index in range(LEGACY_HASH_DIMENSION):
                vector[index] = digest[index % len(digest)] ^ (index & 0xFF)
        else:
            for word in words:
                word_hash = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
                for offset in range(5):
                    dimension = (word_hash + offset * 137) % LEGACY_HASH_DIMENSION
                    vector[dimension] += 1.0

        norm = np.linalg.norm(vector)
        if not math.isfinite(float(norm)) or norm == 0:
            vector[0] = 1.0
        else:
            vector = vector / norm
        return vector.tolist()

    def get_embedding(self, text: str) -> List[float]:
        if not isinstance(text, str):
            raise TypeError("text must be a string.")
        return self.get_embeddings([text])[0]

    def get_embeddings(self, texts: List[str]) -> List[List[float]]:
        if not isinstance(texts, list):
            raise TypeError("texts must be a list of strings.")
        if any(not isinstance(text, str) for text in texts):
            raise TypeError("texts must be a list of strings.")
        if not texts:
            return []

        self.initialize()
        if self.provider == LEGACY_PROVIDER:
            return [self._hash_embedding(text) for text in texts]

        try:
            with self._inference_lock:
                encoded = self.model.encode(
                    texts,
                    batch_size=self.batch_size,
                    convert_to_numpy=True,
                    normalize_embeddings=False,
                    show_progress_bar=False,
                )
            vectors = np.asarray(encoded, dtype=np.float64)
            if vectors.ndim == 1 and len(texts) == 1:
                vectors = vectors.reshape(1, -1)
            if vectors.ndim != 2 or vectors.shape[0] != len(texts):
                raise ValueError("Model returned an unexpected embedding batch shape.")
            return [
                self._normalize_vector(vector, SEMANTIC_DIMENSION)
                for vector in vectors
            ]
        except Exception as exc:
            raise RuntimeError(
                f"Sentence Transformers model '{self.model_name}' failed to "
                "produce valid embeddings."
            ) from exc
