import os
import json
import math
import tempfile
import unicodedata
from numbers import Real
import numpy as np
from typing import List, Dict, Any, Optional


class QdrantVectorDB:
    VECTOR_SIZE = 1024

    def __init__(self, db_path: str = "database"):
        self.db_path = db_path
        self.db_file = os.path.join(self.db_path, "qdrant_db.json")
        self.client = None
        self.initialized = False
        self.documents = []  # List of Dict: {id, vector, text, metadata}
        self._load_failed = False
        
        os.makedirs(self.db_path, exist_ok=True)
            
        self.load_local_db()
        
    def initialize_qdrant(self):
        if self.initialized:
            return
        try:
            from qdrant_client import QdrantClient
            # Connect to local docker Qdrant or memory client
            self.client = QdrantClient(path=os.path.join(self.db_path, "qdrant_storage"))
            self.initialized = True
        except ImportError:
            print("[VectorDB] qdrant-client not installed. Running local JSON-backed vector DB.")
            self.client = None

    def load_local_db(self):
        if not os.path.exists(self.db_file):
            self.documents = []
            self._load_failed = False
            return

        try:
            with open(self.db_file, "r", encoding="utf-8") as file:
                documents = json.load(file)
            if not isinstance(documents, list):
                raise ValueError("database root must be a list of documents.")

            validated_documents = []
            seen_ids = set()
            for index, document in enumerate(documents):
                validated = self._validate_document(document, index=index)
                if validated["id"] in seen_ids:
                    raise ValueError(f"duplicate document id at index {index}.")
                seen_ids.add(validated["id"])
                validated_documents.append(validated)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            self._load_failed = True
            raise RuntimeError(
                f"Unable to load or validate vector database '{self.db_file}': {exc}"
            ) from exc

        self.documents = validated_documents
        self._load_failed = False
        print(f"[VectorDB] Loaded {len(self.documents)} chunks from local DB.")

    def save_local_db(self):
        if self._load_failed:
            raise RuntimeError(
                f"Refusing to save vector database '{self.db_file}' after a load failure."
            )
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.db_path,
                delete=False,
            ) as file:
                temporary_path = file.name
                json.dump(
                    self.documents,
                    file,
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, self.db_file)
        except (OSError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Unable to save vector database '{self.db_file}': {exc}"
            ) from exc
        finally:
            if temporary_path and os.path.exists(temporary_path):
                os.remove(temporary_path)

    @classmethod
    def _validate_vector(cls, vector: Any, label: str) -> List[float]:
        if not isinstance(vector, (list, tuple, np.ndarray)):
            raise ValueError(f"{label} must be a sequence of {cls.VECTOR_SIZE} numeric values.")
        values = list(vector)
        if len(values) != cls.VECTOR_SIZE:
            raise ValueError(f"{label} must contain exactly {cls.VECTOR_SIZE} values.")

        validated = []
        for index, value in enumerate(values):
            if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
                raise ValueError(f"{label}[{index}] must be a finite numeric value.")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(
                    f"{label}[{index}] must be a finite numeric value."
                ) from exc
            if not math.isfinite(number):
                raise ValueError(f"{label}[{index}] must be a finite numeric value.")
            validated.append(number)
        return validated

    @classmethod
    def _validate_document(cls, document: Any, index: Optional[int] = None) -> Dict[str, Any]:
        position = f" at index {index}" if index is not None else ""
        if not isinstance(document, dict):
            raise ValueError(f"document{position} must be an object.")

        doc_id = document.get("id")
        if not isinstance(doc_id, str) or not doc_id.strip():
            raise ValueError(f"document id{position} must be a non-empty string.")
        text = document.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"document text{position} must be a non-empty string.")
        metadata = document.get("metadata")
        if not isinstance(metadata, dict):
            raise ValueError(f"document metadata{position} must be an object.")
        try:
            json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"document metadata{position} must contain JSON-safe values.") from exc

        validated = dict(document)
        validated["vector"] = cls._validate_vector(
            document.get("vector"),
            f"document vector{position}",
        )
        return validated

    def upsert(self, doc_id: str, vector: List[float], text: str, metadata: Dict[str, Any]):
        if not isinstance(doc_id, str) or not doc_id.strip():
            raise ValueError("doc_id must be a non-empty string.")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string.")
        if not isinstance(metadata, dict):
            raise ValueError("metadata must be a dictionary.")
        try:
            json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError("metadata must contain JSON-safe values.") from exc
        vector = self._validate_vector(vector, "vector")

        doc = {
            "id": doc_id,
            "vector": vector,
            "text": text,
            "metadata": metadata
        }
        previous_documents = self.documents
        self.documents = [
            d for d in self.documents
            if not isinstance(d, dict) or d.get("id") != doc_id
        ]
        self.documents.append(doc)
        try:
            self.save_local_db()
        except Exception:
            self.documents = previous_documents
            raise
        
        # Also try Qdrant client upsert
        self.initialize_qdrant()
        if self.client:
            try:
                from qdrant_client.models import PointStruct, VectorParams, Distance
                # Ensure collection exists
                collections = self.client.get_collections().collections
                exists = any(c.name == "disaster_sops" for c in collections)
                if not exists:
                    self.client.create_collection(
                        collection_name="disaster_sops",
                        vectors_config=VectorParams(size=1024, distance=Distance.COSINE)
                    )
                
                # Check point ID conversion
                # qdrant requires int or uuid. We can hash doc_id string to int
                import uuid
                u_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, doc_id))
                self.client.upsert(
                    collection_name="disaster_sops",
                    points=[
                        PointStruct(
                            id=u_id,
                            vector=vector,
                            payload={"text": text, **metadata}
                        )
                    ]
                )
            except Exception as e:
                print(f"[VectorDB] Qdrant upsert failed: {e}")

    def clear(self):
        previous_documents = self.documents
        self.documents = []
        try:
            self.save_local_db()
        except Exception:
            self.documents = previous_documents
            raise
        self.initialize_qdrant()
        if self.client:
            try:
                self.client.delete_collection("disaster_sops")
            except Exception:
                pass

    def delete_by_prefix(self, prefix: str) -> int:
        """
        Removes every stored chunk whose id starts with `prefix` (a source
        filename), so re-indexing a new version of a document leaves no stale
        chunks behind. Returns the number of chunks removed.
        """
        if not isinstance(prefix, str):
            raise ValueError("prefix must be a string.")
        removed = [
            d for d in self.documents
            if isinstance(d, dict)
            and isinstance(d.get("id"), str)
            and d["id"].startswith(prefix)
        ]
        if not removed:
            return 0
        previous_documents = self.documents
        self.documents = [
            d for d in self.documents
            if not (
                isinstance(d, dict)
                and isinstance(d.get("id"), str)
                and d["id"].startswith(prefix)
            )
        ]
        try:
            self.save_local_db()
        except Exception:
            self.documents = previous_documents
            raise
        self.initialize_qdrant()
        if self.client:
            try:
                import uuid
                from qdrant_client.models import PointIdsList
                ids = [str(uuid.uuid5(uuid.NAMESPACE_DNS, d["id"])) for d in removed]
                self.client.delete(
                    collection_name="disaster_sops",
                    points_selector=PointIdsList(points=ids),
                )
            except Exception as e:
                print(f"[VectorDB] Qdrant delete failed: {e}")
        return len(removed)

    def cosine_similarity(self, v1: List[float], v2: List[float]) -> float:
        a = np.asarray(self._validate_vector(v1, "first vector"), dtype=np.float64)
        b = np.asarray(self._validate_vector(v2, "second vector"), dtype=np.float64)
        scale_a = np.max(np.abs(a))
        scale_b = np.max(np.abs(b))
        if scale_a == 0 or scale_b == 0:
            return 0.0
        a = a / scale_a
        b = b / scale_b
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return float(np.dot(a, b) / (norm_a * norm_b))

    _STOP_WORDS = {
        "what", "does", "say", "about", "and", "the", "in", "of", "to", "a", 
        "an", "is", "for", "on", "with", "as", "by", "from", "at", "it", "this",
        "that", "are", "be", "or", "which"
    }

    @staticmethod
    def _clean_token(w: str) -> str:
        return "".join(
            character
            for character in w.lower()
            if character.isalnum() or unicodedata.category(character).startswith("M")
        )

    @staticmethod
    def _stem_token(w: str) -> str:
        clean = "".join(
            character
            for character in w.lower()
            if character.isalnum() or unicodedata.category(character).startswith("M")
        )
        for suffix in ("ies", "es", "s", "ing", "ed"):
            if clean.endswith(suffix) and len(clean) > len(suffix) + 2:
                return clean[:-len(suffix)]
        return clean

    def sparse_score(self, query: str, document_text: str) -> float:
        """
        BM25-style keyword matching score with punctuation stripping and stemming.
        """
        raw_q_words = [self._clean_token(w) for w in query.split()]
        q_words = [w for w in raw_q_words if w and w not in self._STOP_WORDS]
        if not q_words:
            q_words = [w for w in raw_q_words if w]
        if not q_words:
            return 0.0

        q_stems = [self._stem_token(w) for w in q_words]
        doc_raw = [self._clean_token(w) for w in document_text.split()]
        doc_words = [w for w in doc_raw if w]
        if not doc_words:
            return 0.0
        doc_stems = [self._stem_token(w) for w in doc_words]
        doc_text_clean = " ".join(doc_words)

        score = 0.0
        for qw, qs in zip(q_words, q_stems):
            tf = doc_words.count(qw) + doc_stems.count(qs)
            if tf == 0 and (qw in doc_text_clean or qs in doc_text_clean):
                tf = 1
            if tf > 0:
                score += (tf / (tf + 1.2)) * 1.5
        return score

    def search(self, 
               query_vector: List[float], 
               query_text: str, 
               top_k: int = 5, 
               mode: str = "hybrid", 
               filters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """
        Performs vector, keyword, or hybrid search with metadata filters.
        """
        query_vector = self._validate_vector(query_vector, "query_vector")
        if not isinstance(query_text, str):
            raise ValueError("query_text must be a string.")
        if filters is not None and not isinstance(filters, dict):
            raise ValueError("filters must be a dictionary or None.")

        # Filter documents first
        filtered_docs = []
        for doc in self.documents:
            if not isinstance(doc, dict):
                continue
            if (
                not isinstance(doc.get("id"), str)
                or not isinstance(doc.get("text"), str)
                or not isinstance(doc.get("metadata"), dict)
            ):
                continue
            match = True
            if filters:
                for k, v in filters.items():
                    if v and v != "Any" and v != "All":
                        metadata = doc["metadata"]
                        doc_val = metadata.get(k)
                        try:
                            matches_value = str(doc_val).casefold() == str(v).casefold()
                        except (TypeError, ValueError):
                            matches_value = False
                        if not matches_value:
                            match = False
                            break
            if match:
                filtered_docs.append(doc)
                
        results = []
        
        if mode == "vector":
            # Dense Vector Search
            for doc in filtered_docs:
                sim = self.cosine_similarity(query_vector, doc["vector"])
                results.append({
                    "id": doc["id"],
                    "text": doc["text"],
                    "metadata": doc["metadata"],
                    "score": round(sim, 4),
                    "search_type": "vector"
                })
            results.sort(key=lambda x: x["score"], reverse=True)
            return results[:top_k]
            
        elif mode == "keyword":
            # Sparse Keyword Search
            for doc in filtered_docs:
                k_score = self.sparse_score(query_text, doc["text"])
                if k_score > 0:
                    results.append({
                        "id": doc["id"],
                        "text": doc["text"],
                        "metadata": doc["metadata"],
                        "score": round(k_score, 4),
                        "search_type": "keyword"
                    })
            results.sort(key=lambda x: x["score"], reverse=True)
            return results[:top_k]
            
        else:  # Hybrid search
            # We score both Vector and Keyword, then use Reciprocal Rank Fusion (RRF) 
            # or normalized weighted addition. Let's do a weighted addition of normalized scores.
            dense_scores = []
            sparse_scores = []
            
            for doc in filtered_docs:
                d_val = self.cosine_similarity(query_vector, doc["vector"])
                s_val = self.sparse_score(query_text, doc["text"])
                dense_scores.append((doc, d_val))
                sparse_scores.append((doc, s_val))
                
            # Normalize sparse scores
            max_s = max([s for _, s in sparse_scores], default=1.0)
            if max_s == 0:
                max_s = 1.0
                
            for idx, doc in enumerate(filtered_docs):
                d_val = dense_scores[idx][1]
                s_val_norm = sparse_scores[idx][1] / max_s
                
                # Hybrid score: 70% vector + 30% keyword
                hybrid_score = 0.7 * d_val + 0.3 * s_val_norm
                
                results.append({
                    "id": doc["id"],
                    "text": doc["text"],
                    "metadata": doc["metadata"],
                    "score": round(hybrid_score, 4),
                    "search_type": "hybrid",
                    "breakdown": {
                        "vector_score": round(d_val, 4),
                        "keyword_score_norm": round(s_val_norm, 4)
                    }
                })
                
            results.sort(key=lambda x: x["score"], reverse=True)
            return results[:top_k]
