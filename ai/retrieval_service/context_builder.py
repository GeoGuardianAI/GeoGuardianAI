import os
import re
from typing import Any, Dict, List, Optional

from ai.retrieval_service.explainability import page_reference


DEFAULT_CONTEXT_MAX_CHARS = 16000
_CITATION_SNIPPET_MAX_CHARS = 320


def _configured_context_limit() -> int:
    value = os.getenv(
        "GEOGUARDIAN_RAG_CONTEXT_MAX_CHARS",
        str(DEFAULT_CONTEXT_MAX_CHARS),
    )
    try:
        limit = int(value)
    except ValueError as exc:
        raise ValueError(
            "GEOGUARDIAN_RAG_CONTEXT_MAX_CHARS must be a positive integer."
        ) from exc
    if limit <= 0:
        raise ValueError(
            "GEOGUARDIAN_RAG_CONTEXT_MAX_CHARS must be a positive integer."
        )
    return limit


def _non_empty_string(value: Any) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


class GroundedContextBuilder:
    """Build bounded, source-preserving evidence blocks for grounded answers."""

    def __init__(self, max_chars: Optional[int] = None):
        configured_limit = (
            _configured_context_limit() if max_chars is None else max_chars
        )
        if (
            isinstance(configured_limit, bool)
            or not isinstance(configured_limit, int)
            or configured_limit <= 0
        ):
            raise ValueError("max_chars must be a positive integer.")
        self.max_chars = configured_limit

    def build(self, hits: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not isinstance(hits, list):
            raise ValueError("hits must be a list.")

        passages = []
        citations = []
        context_parts = []
        seen_chunks = set()
        seen_texts_without_ids = set()
        omitted_for_budget = 0
        char_count = 0

        for hit in hits:
            if not isinstance(hit, dict):
                continue
            text = hit.get("text")
            if not isinstance(text, str) or not text.strip():
                continue

            metadata = hit.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            document_id = _non_empty_string(metadata.get("document_id"))
            filename = next(
                (
                    value
                    for key in ("filename", "source_file", "source", "title")
                    if (value := _non_empty_string(metadata.get(key))) is not None
                ),
                None,
            )
            chunk_id = _non_empty_string(metadata.get("chunk_id")) or _non_empty_string(
                hit.get("id")
            )
            if chunk_id:
                identity = (document_id, filename, chunk_id)
                if identity in seen_chunks:
                    continue
                seen_chunks.add(identity)
            else:
                normalized_text = re.sub(r"\s+", " ", text).strip().casefold()
                identity = (document_id, filename, normalized_text)
                if identity in seen_texts_without_ids:
                    continue
                seen_texts_without_ids.add(identity)

            page_number, page_status = page_reference(metadata)
            if not (filename and filename.casefold().endswith(".pdf")):
                page_number = None
                page_status = "document_only"
            citation_type = {
                "known": "exact_pdf_page",
                "legacy_page_unknown": "legacy_page_unknown",
                "document_only": "document_only",
            }[page_status]
            start_char = metadata.get("start_char")
            end_char = metadata.get("end_char")
            valid_offsets = (
                isinstance(start_char, int)
                and not isinstance(start_char, bool)
                and start_char >= 0
                and isinstance(end_char, int)
                and not isinstance(end_char, bool)
                and end_char >= start_char
            )

            citation_id = f"E{len(passages) + 1}"
            header_parts = [citation_id]
            if filename:
                header_parts.append(f"Source: {filename}")
            if document_id:
                header_parts.append(f"Document ID: {document_id}")
            if chunk_id:
                header_parts.append(f"Chunk ID: {chunk_id}")
            if page_number is not None:
                header_parts.append(f"PDF page: {page_number}")
            elif citation_type == "legacy_page_unknown":
                header_parts.append("PDF page: unknown (legacy)")
            if valid_offsets:
                header_parts.append(f"Characters: {start_char}-{end_char}")
            rendered = f"[{' | '.join(header_parts)}]\n{text}"
            separator_length = 2 if context_parts else 0
            if char_count + separator_length + len(rendered) > self.max_chars:
                omitted_for_budget += 1
                continue

            snippet = text[:_CITATION_SNIPPET_MAX_CHARS]
            citation = {
                "citation_id": citation_id,
                "document_id": document_id,
                "filename": filename,
                "chunk_id": chunk_id,
                "page_number": page_number,
                "citation_type": citation_type,
                "snippet": snippet,
                "snippet_truncated": len(text) > len(snippet),
            }
            if valid_offsets:
                citation["start_char"] = start_char
                citation["end_char"] = end_char

            passage = {
                **citation,
                "source_text": text,
            }
            passages.append(passage)
            citations.append(citation)
            context_parts.append(rendered)
            char_count += separator_length + len(rendered)

        return {
            "status": "evidence_found" if passages else "evidence_insufficient",
            "context": "\n\n".join(context_parts),
            "passages": passages,
            "citations": citations,
            "char_count": char_count,
            "max_chars": self.max_chars,
            "omitted_for_budget": omitted_for_budget,
        }
