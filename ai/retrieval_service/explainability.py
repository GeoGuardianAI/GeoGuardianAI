import math
from numbers import Real
from typing import List, Dict, Any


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

            source = metadata.get("title")
            if isinstance(source, str) and source.strip():
                source = source.strip()
                source_key = source.casefold()
                if source_key not in source_keys:
                    source_keys.add(source_key)
                    sources.append(source)
                citation["document"] = source

            page = metadata.get("pages")
            if isinstance(page, bool):
                page = None
            elif isinstance(page, Real):
                try:
                    valid_page = math.isfinite(float(page)) and page > 0
                except (TypeError, ValueError, OverflowError):
                    valid_page = False
                if not valid_page:
                    page = None
            elif isinstance(page, str):
                page = page.strip() or None
            else:
                page = None

            if page is not None:
                page_key = page.casefold() if isinstance(page, str) else page
                if page_key not in page_keys:
                    page_keys.add(page_key)
                    pages.append(page)
                citation["page"] = page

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
