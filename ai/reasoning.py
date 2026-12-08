import re
from typing import Any, Dict, List, Optional

from ai.retrieval_service.explainability import page_reference

# Rule-language markers used to distill *verbatim* SOP clauses from documents.
# Sentences that do not contain one of these markers are NOT surfaced as "SOP rules"
# -- this enforces the "don't claim the SOP says X unless the document says X" invariant.
_RULE_KEYWORDS = (
    "must", "shall", "should", "required", "requires", "require",
    "prohibit", "not allowed", "exceed", "exceeds", "threshold",
    "mandate", "mandated", "immediately", "re-route", "reroute",
    "position", "establish", "deploy",
)

class ReasoningEngine:
    # ------------------------------------------------------------------ utils
    @staticmethod
    def _split_sentences(text: str) -> List[str]:
        return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text or "") if s.strip()]

    @staticmethod
    def _extract_sop_rules(hits: List[Dict[str, Any]], context_str: str = "") -> List[Dict[str, Any]]:
        """Distills rule-like sentences from retrieved documents.

        A sentence is only surfaced as an "SOP rule" if it appears verbatim in a
        retrieved chunk AND contains rule-language markers. Nothing is invented.
        """
        rules: List[Dict[str, Any]] = []
        seen = set()

        def _ingest(
            text: str,
            source: Optional[str],
            page: Optional[int],
            clause: Optional[str],
            page_status: str,
        ):
            for sentence in ReasoningEngine._split_sentences(text):
                low = sentence.lower()
                if any(k in low for k in _RULE_KEYWORDS) and sentence not in seen:
                    seen.add(sentence)
                    rules.append({
                        "rule": sentence,
                        "source": source,
                        "page": page,
                        "page_status": page_status,
                        "clause": clause,
                    })

        for hit in hits[:6]:
            meta = hit.get("metadata", hit.get("payload", {}))
            if not isinstance(meta, dict):
                meta = {}
            page, page_status = page_reference(meta)
            _ingest(
                hit.get("text", ""),
                (
                    meta.get("title")
                    or meta.get("source_file")
                    or meta.get("filename")
                    or meta.get("source")
                ),
                page,
                meta.get("clause") or meta.get("section"),
                page_status,
            )

        if not rules and context_str:
            for block in context_str.split("\n\n"):
                lines = block.split("\n")
                m = (
                    re.match(
                        r"\[Source: (.+?)(?: - Page (\d+)| - Page unknown \(legacy\))?\]",
                        lines[0],
                    )
                    if lines
                    else None
                )
                source = m.group(1) if m else None
                page = int(m.group(2)) if m and m.group(2) else None
                page_status = (
                    "known"
                    if page is not None
                    else "legacy_page_unknown"
                    if m and "Page unknown (legacy)" in lines[0]
                    else "document_only"
                )
                _ingest(
                    "\n".join(lines[1:]),
                    source,
                    page,
                    None,
                    page_status,
                )

        return rules

    @staticmethod
    def _build_evidence(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        evidence_list = []
        valid_hits = [
            hit for hit in hits
            if isinstance(hit, dict)
            and isinstance(hit.get("text"), str)
            and hit["text"].strip()
        ]
        if not valid_hits:
            return []

        KEY_TERMS = ["emergency", "power", "powers", "chairperson", "collector", "chief secretary", "ratification", "evacuat", "hospital", "threshold"]

        def _hit_relevance(h):
            t = h.get("text", "").lower()
            score = h.get("score", 0.0)
            bonus = sum(0.20 for k in KEY_TERMS if k in t)
            return score + bonus

        sorted_hits = sorted(valid_hits, key=_hit_relevance, reverse=True)
        seen_keys = set()
        selected_hits = []
        for h in sorted_hits:
            meta = h.get("metadata", h.get("payload", {}))
            if not isinstance(meta, dict):
                meta = {}
            src = meta.get("title") or meta.get("source_file")
            page, _ = page_reference(meta)
            record_id = meta.get("chunk_id") or h.get("id")
            key = (
                meta.get("document_id") or src,
                record_id if isinstance(record_id, str) else h.get("text"),
                page,
            )
            if key not in seen_keys:
                seen_keys.add(key)
                selected_hits.append(h)
            if len(selected_hits) >= 4:
                break

        if len(selected_hits) < 3:
            for h in sorted_hits:
                if h not in selected_hits:
                    selected_hits.append(h)
                if len(selected_hits) >= 3:
                    break

        for hit in selected_hits:
            meta = hit.get("metadata", hit.get("payload", {}))
            if not isinstance(meta, dict):
                meta = {}
            paragraph = hit["text"]
            page, page_status = page_reference(meta)
            score = hit.get("score")
            conf = (
                int(min(95, max(30, score * 100 * 1.1)))
                if isinstance(score, (int, float))
                else None
            )
            evidence = {
                "source": (
                    meta.get("title")
                    or meta.get("source_file")
                    or meta.get("filename")
                    or meta.get("source")
                ),
                "page": page,
                "page_number": page,
                "page_status": page_status,
                "section": meta.get("section"),
                "paragraph": paragraph,
                "highlight": paragraph[:80] + "...",
                "confidence": conf,
            }
            for key in ("document_id", "chunk_id"):
                value = meta.get(key)
                if isinstance(value, str) and value.strip():
                    evidence[key] = value
            if "chunk_id" not in evidence:
                record_id = hit.get("id")
                if isinstance(record_id, str) and record_id.strip():
                    evidence["chunk_id"] = record_id
            for key in ("start_char", "end_char", "chunk_index"):
                value = meta.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    evidence[key] = value
            for key in (
                "embedding_provider",
                "embedding_model",
                "embedding_dimension",
            ):
                value = meta.get(key)
                if isinstance(value, (str, int)) and not isinstance(value, bool):
                    evidence[key] = value
            evidence_list.append(evidence)
        return evidence_list

    @staticmethod
    def _base_confidence(hits: List[Dict[str, Any]]) -> int:
        if not hits:
            return 0
        top = hits[:3]
        avg = sum(h.get("score", 0.0) for h in top) / len(top)
        return max(25, min(95, int(avg * 100 * 1.1)))

    @staticmethod
    def _insufficient_verified_data(evidence, sop_rules) -> Dict[str, Any]:
        message = (
            "INSUFFICIENT VERIFIED DATA: Caller-provided values are not traceable "
            "telemetry, and no authoritative station-specific threshold with "
            "verified source, station applicability, units, and reference datum "
            "is available. No severity assessment or evacuation/dispatch "
            "recommendation is made."
        )
        return {
            "decision": message,
            "priority": None,
            "confidence": 0,
            "severity": "Unknown",
            "risk": {
                "level": "Unknown",
                "summary": message,
                "threshold_conflict": None,
                "conflicting_thresholds": [],
            },
            "reasoning": [message],
            "evidence": evidence,
            "sop_rules": sop_rules,
            "alternatives": [],
            "impact": {
                "people": None,
                "roads_blocked": None,
                "bridges_damaged": None,
                "eta": None,
            },
            "recommendations": [],
            "knowledge_graph_path": [],
        }

    # ----------------------------------------------------------- public entry
    @staticmethod
    def process(query: str, retrieval_context: Any = None, llm_response: str = "",
                incident: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Builds a structured response from retrieved material without treating
        caller-supplied incident data as verified telemetry.
        """
        q = query.lower().strip()
        ctx = retrieval_context if isinstance(retrieval_context, dict) else {}
        hits = ctx.get("hits", []) or []
        context_str = ctx.get("context", "")

        evidence = ReasoningEngine._build_evidence(hits)
        sop_rules = ReasoningEngine._extract_sop_rules(hits, context_str)

        if isinstance(incident, dict) and incident:
            return ReasoningEngine._insufficient_verified_data(evidence, sop_rules)
        return ReasoningEngine._reason_query(q, evidence, sop_rules, hits)

    # ----------------------------------------------- query-driven reasoning
    @staticmethod
    def _reason_query(q: str, evidence, sop_rules, hits) -> Dict[str, Any]:
        is_info = any(k in q for k in [
            "rule", "rules", "act", "summarize", "summary", "what does", "what is", "what are",
            "explain", "guideline", "guidelines", "authority", "powers", "preparedness", "standard",
            "standards", "sop", "sops", "protocol", "protocols", "plan", "plans", "mandate", "mandated",
            "trigger", "triggers", "role", "how", "define", "according", "minimum"
        ])
        if not is_info:
            return ReasoningEngine._insufficient_verified_data(evidence, sop_rules)

        if evidence:
            source = evidence[0]["source"]
            message = (
                "DOCUMENT REVIEW: Retrieved material is available for informational "
                "use only; it does not establish verified live telemetry or a "
                "station-specific operational threshold."
            )
            reasoning = [f"Retrieved material source: {source or 'unknown'}."]
            confidence = ReasoningEngine._base_confidence(hits)
            path = ["Document review", source] if source else ["Document review"]
        else:
            message = (
                "INSUFFICIENT VERIFIED DOCUMENTATION: No source passages were "
                "retrieved. The ordinary assistant response remains informational; "
                "no operational assessment is made."
            )
            reasoning = [message]
            confidence = 0
            path = []

        return {
            "decision": message,
            "priority": None,
            "confidence": confidence,
            "severity": "Informational",
            "risk": {
                "level": "Informational",
                "summary": message,
                "threshold_conflict": None,
                "conflicting_thresholds": [],
            },
            "reasoning": reasoning,
            "evidence": evidence,
            "sop_rules": sop_rules,
            "alternatives": [],
            "impact": {
                "people": None,
                "roads_blocked": None,
                "bridges_damaged": None,
                "eta": None,
            },
            "recommendations": [],
            "knowledge_graph_path": path,
        }