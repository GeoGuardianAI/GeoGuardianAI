import hashlib
import math
import numpy as np
from typing import List


class BGEEmbeddingModel:
    def __init__(self):
        self.model = None
        self.initialized = False
        self.provider = "hash_fallback"

    def initialize(self):
        if self.initialized:
            return
        try:
            from sentence_transformers import SentenceTransformer

            self.model = SentenceTransformer(
                "BAAI/bge-large-en-v1.5",
                local_files_only=True,
            )
            self.provider = "sentence_transformers"
        except Exception:
            self.model = None
            self.provider = "hash_fallback"
        self.initialized = True

    def get_embedding(self, text: str) -> List[float]:
        if not isinstance(text, str):
            raise TypeError("text must be a string.")
        self.initialize()

        if self.provider == "sentence_transformers":
            try:
                embedding = self.model.encode(text)
                return self._normalize_vector(embedding)
            except Exception as exc:
                raise RuntimeError(
                    "The sentence-transformers provider failed to produce a valid embedding."
                ) from exc

        return self._hash_embedding(text)

    @staticmethod
    def _normalize_vector(values) -> List[float]:
        try:
            vector = np.asarray(values, dtype=np.float64).reshape(-1)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Embedding must contain numeric values.") from exc

        if vector.size != 1024:
            raise ValueError("Embedding must contain exactly 1024 values.")
        if not np.isfinite(vector).all():
            raise ValueError("Embedding values must all be finite.")

        norm = float(np.linalg.norm(vector))
        if not math.isfinite(norm) or norm == 0:
            raise ValueError("Embedding must have a finite, non-zero norm.")
        return (vector / norm).tolist()

    @staticmethod
    def _hash_embedding(text: str) -> List[float]:
        # This deterministic hash vectorizer is a compatibility fallback, not a
        # BGE or semantic embedding model.
        vector = np.zeros(1024)
        words = [w.strip(".,!?;:()[]\"'") for w in text.lower().split() if len(w) > 2]

        if not words:
            h = hashlib.sha256(text.encode('utf-8')).digest()
            for i in range(1024):
                val = h[i % len(h)] ^ (i & 0xFF)
                vector[i] = val
        else:
            for word in words:
                h = int(hashlib.md5(word.encode('utf-8')).hexdigest(), 16)
                for offset in range(5):
                    dim = (h + offset * 137) % 1024
                    vector[dim] += 1.0

        norm = np.linalg.norm(vector)
        if not math.isfinite(float(norm)) or norm == 0:
            vector[0] = 1.0
        else:
            vector = vector / norm
        return vector.tolist()

    def get_embeddings(self, texts: List[str]) -> List[List[float]]:
        if not isinstance(texts, list):
            raise TypeError("texts must be a list of strings.")
        return [self.get_embedding(t) for t in texts]
