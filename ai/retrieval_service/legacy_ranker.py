import unicodedata
from typing import Any, Callable, Dict, List, Optional

import numpy as np


STOP_WORDS = {
    "what", "does", "say", "about", "and", "the", "in", "of", "to", "a",
    "an", "is", "for", "on", "with", "as", "by", "from", "at", "it", "this",
    "that", "are", "be", "or", "which",
}


def clean_token(word: str) -> str:
    return "".join(
        character
        for character in word.lower()
        if character.isalnum() or unicodedata.category(character).startswith("M")
    )


def stem_token(word: str) -> str:
    clean = clean_token(word)
    for suffix in ("ies", "es", "s", "ing", "ed"):
        if clean.endswith(suffix) and len(clean) > len(suffix) + 2:
            return clean[:-len(suffix)]
    return clean


def sparse_score(query: str, document_text: str) -> float:
    raw_query_words = [clean_token(word) for word in query.split()]
    query_words = [
        word for word in raw_query_words if word and word not in STOP_WORDS
    ]
    if not query_words:
        query_words = [word for word in raw_query_words if word]
    if not query_words:
        return 0.0

    query_stems = [stem_token(word) for word in query_words]
    document_words = [
        clean_token(word) for word in document_text.split()
    ]
    document_words = [word for word in document_words if word]
    if not document_words:
        return 0.0
    document_stems = [stem_token(word) for word in document_words]
    document_text_clean = " ".join(document_words)

    score = 0.0
    for query_word, query_stem in zip(query_words, query_stems):
        term_frequency = (
            document_words.count(query_word) + document_stems.count(query_stem)
        )
        if term_frequency == 0 and (
            query_word in document_text_clean
            or query_stem in document_text_clean
        ):
            term_frequency = 1
        if term_frequency > 0:
            score += (term_frequency / (term_frequency + 1.2)) * 1.5
    return score


def cosine_similarity(first: Any, second: Any) -> float:
    first_vector = np.asarray(first, dtype=np.float64)
    second_vector = np.asarray(second, dtype=np.float64)
    if (
        first_vector.ndim != 1
        or second_vector.ndim != 1
        or first_vector.size != second_vector.size
        or not np.isfinite(first_vector).all()
        or not np.isfinite(second_vector).all()
    ):
        raise ValueError("Vectors must be finite one-dimensional arrays of equal size.")

    scale_first = np.max(np.abs(first_vector))
    scale_second = np.max(np.abs(second_vector))
    if scale_first == 0 or scale_second == 0:
        return 0.0
    first_vector = first_vector / scale_first
    second_vector = second_vector / scale_second
    norm_first = np.linalg.norm(first_vector)
    norm_second = np.linalg.norm(second_vector)
    if norm_first == 0 or norm_second == 0:
        return 0.0
    return float(
        np.dot(first_vector, second_vector) / (norm_first * norm_second)
    )


def search_documents(
    documents: List[Dict[str, Any]],
    query_vector: List[float],
    query_text: str,
    top_k: int,
    mode: str,
    filters: Optional[Dict[str, Any]],
    validate_vector: Callable[[Any, str], List[float]],
    cosine: Callable[[List[float], List[float]], float],
    score_sparse: Callable[[str, str], float],
) -> List[Dict[str, Any]]:
    filtered_documents = []
    for document in documents:
        if (
            not isinstance(document, dict)
            or not isinstance(document.get("id"), str)
            or not isinstance(document.get("text"), str)
            or not isinstance(document.get("metadata"), dict)
        ):
            continue
        if filters:
            matches = True
            for key, value in filters.items():
                if value and value not in ("Any", "All"):
                    document_value = document["metadata"].get(key)
                    try:
                        matched_value = (
                            str(document_value).casefold() == str(value).casefold()
                        )
                    except (TypeError, ValueError):
                        matched_value = False
                    if not matched_value:
                        matches = False
                        break
            if not matches:
                continue
        filtered_documents.append(document)

    if mode == "vector":
        results = []
        for document in filtered_documents:
            similarity = cosine(
                query_vector,
                validate_vector(document.get("vector"), "document vector"),
            )
            results.append({
                "id": document["id"],
                "text": document["text"],
                "metadata": document["metadata"],
                "score": round(similarity, 4),
                "search_type": "vector",
            })
        results.sort(key=lambda result: result["score"], reverse=True)
        return results[:top_k]

    if mode == "keyword":
        results = []
        for document in filtered_documents:
            keyword_score = score_sparse(query_text, document["text"])
            if keyword_score > 0:
                results.append({
                    "id": document["id"],
                    "text": document["text"],
                    "metadata": document["metadata"],
                    "score": round(keyword_score, 4),
                    "search_type": "keyword",
                })
        results.sort(key=lambda result: result["score"], reverse=True)
        return results[:top_k]

    dense_scores = []
    for document in filtered_documents:
        dense_scores.append((
            document,
            cosine(
                query_vector,
                validate_vector(document.get("vector"), "document vector"),
            ),
        ))
    sparse_scores = [
        score_sparse(query_text, document["text"])
        for document in filtered_documents
    ]

    max_sparse_score = max(sparse_scores, default=1.0)
    if max_sparse_score == 0:
        max_sparse_score = 1.0

    results = []
    for index, document in enumerate(filtered_documents):
        dense_score = dense_scores[index][1]
        normalized_sparse_score = sparse_scores[index] / max_sparse_score
        hybrid_score = 0.7 * dense_score + 0.3 * normalized_sparse_score
        results.append({
            "id": document["id"],
            "text": document["text"],
            "metadata": document["metadata"],
            "score": round(hybrid_score, 4),
            "search_type": "hybrid",
            "breakdown": {
                "vector_score": round(dense_score, 4),
                "keyword_score_norm": round(normalized_sparse_score, 4),
            },
        })

    results.sort(key=lambda result: result["score"], reverse=True)
    return results[:top_k]
