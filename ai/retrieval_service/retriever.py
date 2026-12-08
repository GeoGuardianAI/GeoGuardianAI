import re
from typing import List, Dict, Any, Optional, Protocol
from ai.retrieval_service.explainability import (
    ExplainableAILogger,
    page_reference,
)

# Official document keyword mapping for document-specific queries
DOCUMENT_KEYWORDS = {
    "disaster_management_rule_2005.pdf": [
        "rule 2005", "rules 2005", "disaster management rule", "management rule 2005",
        "dm rule", "dm rules", "rules, 2005"
    ],
    "district_preparedness_sop.pdf": [
        "district disaster management authority sop", "district preparedness",
        "capacity building", "preparedness sop", "ddma sop"
    ],
    "urban_flooding_guidelines.pdf": [
        "management of urban flooding", "urban flooding guidelines", "urban flood guidelines"
    ],
    "flood_management_guidelines.pdf": [
        "management of floods", "flood management guidelines", "ndma flood guidelines"
    ],
    "urban_flooding_sop.pdf": [
        "urban flooding sop", "mohua sop", "mohua"
    ],
    "pune_district_disaster_management_plan.pdf": [
        "pune district disaster management plan", "pune ddmp", "ddmp pune"
    ],
    "state_disaster_management_plan_2023.pdf": [
        "state disaster management plan", "sdmp", "maharashtra sdmp"
    ],
}


class VectorSearchStore(Protocol):
    @property
    def documents(self) -> List[Dict[str, Any]]:
        ...

    def search(
        self,
        query_vector: List[float],
        query_text: str,
        top_k: int = 5,
        mode: str = "hybrid",
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        ...


class QueryEmbedder(Protocol):
    def get_embedding(self, text: str) -> List[float]:
        ...


class SOPRetriever:
    def __init__(self, db: VectorSearchStore, embedder: QueryEmbedder):
        self.db = db
        self.embedder = embedder

    def _reranking_status(
        self,
        hits: List[Dict[str, Any]],
        search_mode: str,
    ) -> Dict[str, Any]:
        if (
            search_mode != "hybrid"
            or getattr(self.db, "storage_backend", None) != "chromadb"
        ):
            return {"status": "not_applicable"}
        if not getattr(self.db, "reranking_enabled", False):
            return {"status": "disabled", "enabled": False}

        statuses = [
            hit.get("reranking_status")
            for hit in hits
            if isinstance(hit, dict) and isinstance(hit.get("reranking_status"), str)
        ]
        if not statuses:
            status = "not_run"
        elif "unavailable" in statuses:
            status = "unavailable"
        elif "applied" in statuses:
            status = "applied"
        else:
            status = statuses[0]

        reranker = getattr(self.db, "reranker", None)
        report = {
            "status": status,
            "enabled": True,
            "provider": getattr(reranker, "provider", None),
            "model": getattr(
                reranker,
                "model_name",
                getattr(self.db, "reranking_model", None),
            ),
            "candidate_limit": getattr(
                self.db,
                "reranking_candidate_limit",
                None,
            ),
        }
        if status == "applied":
            report["score_semantics"] = "uncalibrated_relevance"
        if status == "unavailable":
            report["error"] = next(
                (
                    hit["reranking_error"]
                    for hit in hits
                    if isinstance(hit, dict)
                    and isinstance(hit.get("reranking_error"), str)
                ),
                "Cross-Encoder reranking failed; RRF order was retained.",
            )
        return report

    def get_document_text(
        self,
        document_id: str,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Return ordered text only for the exact selected indexed document ID."""
        hits = self.get_document_hits(document_id, filters)
        if not hits:
            return None

        assembled = ""
        previous_chunk = ""
        for hit in hits:
            chunk_text = hit["text"].strip()
            if not assembled:
                assembled = chunk_text
                previous_chunk = chunk_text
                continue

            overlap_limit = min(512, len(previous_chunk), len(chunk_text))
            overlap = next(
                (
                    size
                    for size in range(overlap_limit, 7, -1)
                    if previous_chunk.endswith(chunk_text[:size])
                ),
                0,
            )
            if overlap:
                assembled += chunk_text[overlap:]
            else:
                previous_line = previous_chunk.rstrip().splitlines()[-1]
                first_line = chunk_text.lstrip().splitlines()[0]
                starts_new_item = bool(
                    re.match(r"^(?:[-*•]|\d+[.)]\s+[A-Z])", first_line)
                )
                starts_new_heading = first_line.isupper() and len(first_line.split()) > 1
                separator = (
                    "\n\n"
                    if previous_line.endswith((".", ":", "!", "?"))
                    or starts_new_item
                    or starts_new_heading
                    else " "
                )
                assembled += separator + chunk_text
            previous_chunk = chunk_text

        return assembled or None

    def get_document_hits(
        self,
        document_id: str,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """Return ordered, source-preserving chunks from one exact document ID."""
        if not isinstance(document_id, str) or not document_id.strip():
            return []

        chunks = []
        for position, document in enumerate(self.db.documents):
            metadata = document.get("metadata")
            text = document.get("text")
            if (
                isinstance(metadata, dict)
                and metadata.get("document_id") == document_id
                and isinstance(text, str)
                and text.strip()
            ):
                if filters and any(
                    value
                    and value not in ("Any", "All")
                    and str(metadata.get(key)).casefold() != str(value).casefold()
                    for key, value in filters.items()
                    if key != "document_id"
                ):
                    continue
                match = re.search(r"_chunk_(\d+)$", document.get("id", ""))
                chunk_index = metadata.get("chunk_index")
                if (
                    isinstance(chunk_index, bool)
                    or not isinstance(chunk_index, int)
                    or chunk_index < 0
                ):
                    chunk_index = int(match.group(1)) if match else None
                chunks.append((chunk_index, position, document, text.strip()))

        chunks.sort(
            key=lambda item: (
                item[0] is None,
                item[0] if item[0] is not None else item[1],
            )
        )
        return [
            {
                "id": document.get("id"),
                "text": text,
                "metadata": dict(document.get("metadata") or {}),
            }
            for _, _, document, text in chunks
        ]
        
    def retrieve_context(self, 
                         query: str, 
                         top_k: int = 8, 
                         search_mode: str = "hybrid", 
                         filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Retrieves matching SOP chunks, filters them, and formats evidence/confidence.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string.")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer.")
        if not isinstance(search_mode, str) or search_mode not in (
            "hybrid",
            "vector",
            "keyword",
        ):
            raise ValueError("search_mode must be 'hybrid', 'vector', or 'keyword'.")

        # Auto-detect if user explicitly mentioned a specific document in the query
        q_low = query.lower()
        doc_filters = dict(filters) if filters else {}
        if "source_file" not in doc_filters and "document_id" not in doc_filters:
            for filename, kw_list in DOCUMENT_KEYWORDS.items():
                if any(kw in q_low for kw in kw_list):
                    doc_filters["source_file"] = filename
                    break

        # Step 1: Embed the query
        query_vector = self.embedder.get_embedding(query)
        
        # Step 2: Search vector DB (hybrid, vector, or keyword)
        # Targeted document queries need wider chunk coverage to capture specific substantive clauses
        effective_top_k = max(top_k, 12) if doc_filters.get("source_file") else top_k
        hits = self.db.search(
            query_vector=query_vector,
            query_text=query,
            top_k=effective_top_k,
            mode=search_mode,
            filters=doc_filters if doc_filters else None
        )
        if hits is None:
            hits = []
        
        # Step 3: Compile explainable evidence & calculate confidence
        confidence = ExplainableAILogger.calculate_confidence(hits)
        evidence = ExplainableAILogger.compile_evidence(hits)
        
        context_parts = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            text = hit.get("text")
            if not isinstance(text, str) or not text.strip():
                continue

            metadata = hit.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}

            title = metadata.get("title")
            if not isinstance(title, str) or not title.strip():
                title = (
                    metadata.get("source_file")
                    or metadata.get("filename")
                    or metadata.get("source")
                )
            if not isinstance(title, str) or not title.strip():
                title = None
            page_number, page_status = page_reference(metadata)

            header_parts = []
            if title is not None:
                header_parts.append(f"Source: {title.strip()}")
            if page_number is not None:
                header_parts.append(f"Page {page_number}")
            elif page_status == "legacy_page_unknown":
                header_parts.append("Page unknown (legacy)")
            header = f"[{' - '.join(header_parts)}]\n" if header_parts else ""
            context_parts.append(f"{header}{text.strip()}")

        context_str = "\n\n".join(context_parts)
        
        return {
            "context": context_str,
            "hits": hits,
            "confidence": confidence,
            "evidence": evidence,
            "reranking": self._reranking_status(hits, search_mode),
        }
