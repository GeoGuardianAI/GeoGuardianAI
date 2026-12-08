import math
from numbers import Real
from typing import List, Dict, Any


def page_reference(metadata: Dict[str, Any]) -> tuple[int | None, str]:
    page_number = metadata.get("page_number")
    if (
        isinstance(page_number, int)
        and not isinstance(page_number, bool)
        and page_number > 0
    ):
        return page_number, "known"

    page_status = metadata.get("page_status")
    if page_status == "legacy_page_unknown":
        return None, "legacy_page_unknown"
    source = (
        metadata.get("source")
        or metadata.get("source_file")
        or metadata.get("filename")
        or metadata.get("title")
    )
    if isinstance(source, str) and source.casefold().endswith(".pdf"):
        return None, "legacy_page_unknown"
    return None, "document_only"


class ExplainableAILogger:
    @staticmethod
    def calculate_confidence(hits: List[Dict[str, Any]]) -> float:
        """
        Returns a heuristic retrieval indicator, not a probability or verified
        confidence score for the generated answer.
        """
        if not hits:
            return 0.0

        valid_scores = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            if "rrf_score" in hit:
                score = hit.get("semantic_score")
                if (
                    isinstance(score, bool)
                    or not isinstance(score, Real)
                    or score <= 0
                ):
                    continue
            elif (
                hit.get("retrieval_method") == "bm25"
                or hit.get("search_type") == "keyword"
            ):
                continue
            else:
                score = hit.get("score")
            if isinstance(score, bool) or not isinstance(score, Real):
                continue
            try:
                score_value = float(score)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(score_value):
                continue
            valid_scores.append(score_value)
            if len(valid_scores) == 3:
                break

        if not valid_scores:
            return 0.0

        # This scaling is only a heuristic retrieval indicator, not a probability.
        avg_score = sum(valid_scores) / len(valid_scores)
        confidence = min(92.0, max(25.0, avg_score * 100.0 * 1.1))

        return round(confidence, 1)

    @staticmethod
    def compile_evidence(hits: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Builds a structured evidence block using only retrieved text and metadata.
        """
        sources = []
        source_keys = set()
        pages = []
        page_keys = set()
        citations = []

        valid_passage_count = 0
        for idx, hit in enumerate(hits):
            if not isinstance(hit, dict):
                continue
            text = hit.get("text")
            if not isinstance(text, str) or not text.strip():
                continue

            valid_passage_count += 1
            metadata = hit.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}

            citation = {
                "rank": idx + 1,
                "snippet": text[:120] + ("..." if len(text) > 120 else ""),
            }
            if "score" in hit:
                citation["score"] = hit["score"]
            search_type = hit.get("search_type")
            if isinstance(search_type, str) and search_type.strip():
                citation["type"] = search_type

            source = (
                metadata.get("title")
                or metadata.get("source_file")
                or metadata.get("filename")
                or metadata.get("source")
            )
            if isinstance(source, str) and source.strip():
                source = source.strip()
                source_key = source.casefold()
                if source_key not in source_keys:
                    source_keys.add(source_key)
                    sources.append(source)
                citation["document"] = source

            page_number, page_status = page_reference(metadata)
            citation["page"] = page_number
            citation["page_number"] = page_number
            citation["page_status"] = page_status
            if page_number is not None and page_number not in page_keys:
                page_keys.add(page_number)
                pages.append(page_number)

            for key in ("document_id", "chunk_id"):
                value = metadata.get(key)
                if isinstance(value, str) and value.strip():
                    citation[key] = value
            if "chunk_id" not in citation:
                record_id = hit.get("id")
                if isinstance(record_id, str) and record_id.strip():
                    citation["chunk_id"] = record_id

            start_char = metadata.get("start_char")
            end_char = metadata.get("end_char")
            if (
                isinstance(start_char, int)
                and not isinstance(start_char, bool)
                and start_char >= 0
                and isinstance(end_char, int)
                and not isinstance(end_char, bool)
                and end_char >= start_char
            ):
                citation["start_char"] = start_char
                citation["end_char"] = end_char
            chunk_index = metadata.get("chunk_index")
            if (
                isinstance(chunk_index, int)
                and not isinstance(chunk_index, bool)
                and chunk_index >= 0
            ):
                citation["chunk_index"] = chunk_index
            for key in (
                "embedding_provider",
                "embedding_model",
                "embedding_dimension",
            ):
                value = metadata.get(key)
                if isinstance(value, (str, int)) and not isinstance(value, bool):
                    citation[key] = value

            citations.append(citation)

        return {
            "primary_source": sources[0] if sources else None,
            "all_sources": sources,
            "pages": pages,
            "citations": citations,
            "reasoning": (
                f"Retrieved {valid_passage_count} valid passage"
                f"{'' if valid_passage_count == 1 else 's'}."
            ),
        }
