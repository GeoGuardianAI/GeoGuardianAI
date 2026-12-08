import pytest

from ai.api.chat import ChatRequest
from ai.reasoning import ReasoningEngine


@pytest.mark.parametrize(
    "incident",
    [
        {
            "location": "Example Station",
            "disaster": "flood",
            "river_level": 2.4,
            "critical_level": 1.8,
        },
        {
            "location": "Example Station",
            "disaster": "flood",
            "river_level": 1.0,
            "critical_level": 1.8,
        },
        {
            "location": "Example Station",
            "disaster": "flood",
            "river_level": "2.4",
            "critical_level": "1.8",
            "river_level_source": "user supplied",
            "river_level_observed_at": "2026-11-20T12:00:00Z",
            "threshold_source": "user supplied",
            "station_id": "Example Station",
            "threshold_units": "m",
            "reference_datum": "unspecified",
        },
    ],
)
def test_caller_supplied_levels_do_not_create_an_evacuation_decision(incident):
    request = ChatRequest(
        query="Assess this incident.",
        session_id="123e4567-e89b-42d3-a456-426614174000",
        incident=incident,
    )

    result = ReasoningEngine.process(
        request.query,
        incident=request.incident,
    )

    assert result["decision"].startswith("INSUFFICIENT VERIFIED DATA:")
    assert result["severity"] == "Unknown"
    assert result["priority"] is None
    assert result["risk"]["level"] == "Unknown"
    assert result["recommendations"] == []
    assert result["alternatives"] == []
    assert result["impact"] == {
        "people": None,
        "roads_blocked": None,
        "bridges_damaged": None,
        "eta": None,
    }


def test_matching_retrieved_threshold_text_does_not_verify_caller_levels():
    request = ChatRequest(
        query="Assess this incident.",
        session_id="123e4567-e89b-42d3-a456-426614174000",
        incident={
            "river_level": 2.4,
            "critical_level": 1.8,
        },
    )
    retrieval_context = {
        "hits": [
            {
                "text": "Evacuate when the river level exceeds 1.8 m.",
                "score": 0.9,
                "metadata": {"title": "Retrieved SOP", "pages": 2},
            }
        ],
        "context": "",
    }

    result = ReasoningEngine.process(
        request.query,
        retrieval_context=retrieval_context,
        incident=request.incident,
    )

    assert result["decision"].startswith("INSUFFICIENT VERIFIED DATA:")
    assert result["sop_rules"][0]["source"] == "Retrieved SOP"
    assert result["severity"] == "Unknown"
    assert result["recommendations"] == []


def test_missing_retrieval_metadata_is_not_fabricated_as_sop_provenance():
    result = ReasoningEngine.process(
        "Assess this incident.",
        retrieval_context={
            "hits": [
                {
                    "text": "Evacuate when the river level exceeds 1.8 m.",
                    "score": 0.9,
                    "metadata": {},
                }
            ],
            "context": "",
        },
        incident={"river_level": 2.4, "critical_level": 1.8},
    )

    assert result["decision"].startswith("INSUFFICIENT VERIFIED DATA:")
    assert result["sop_rules"][0]["source"] is None
    assert result["sop_rules"][0]["page"] is None
    assert result["sop_rules"][0]["clause"] is None
    assert result["evidence"][0]["source"] is None
    assert result["evidence"][0]["page"] is None
    assert result["evidence"][0]["section"] is None
    assert result["recommendations"] == []


def test_no_retrieved_hits_do_not_create_synthetic_evidence():
    result = ReasoningEngine.process(
        "Assess this incident.",
        incident={"river_level": 2.4, "critical_level": 1.8},
    )

    assert result["evidence"] == []
    assert result["sop_rules"] == []
    assert result["decision"].startswith("INSUFFICIENT VERIFIED DATA:")


def test_unverified_tactical_query_does_not_create_a_demo_evacuation():
    result = ReasoningEngine.process("What should we do in the next 30 minutes?")

    assert result["decision"].startswith("INSUFFICIENT VERIFIED DATA:")
    assert result["severity"] == "Unknown"
    assert result["priority"] is None
    assert result["recommendations"] == []
    assert result["alternatives"] == []


def test_informational_rag_reasoning_remains_available():
    result = ReasoningEngine.process(
        "What is the purpose of an evacuation plan?",
        retrieval_context={
            "hits": [
                {
                    "text": "An evacuation plan describes routes and responsibilities.",
                    "score": 0.9,
                    "metadata": {"title": "Emergency Planning Guide", "pages": 4},
                }
            ],
            "context": "",
        },
    )

    assert result["severity"] == "Informational"
    assert result["evidence"][0]["source"] == "Emergency Planning Guide"
    assert result["evidence"][0]["page"] is None
    assert result["recommendations"] == []


def test_reasoning_cites_actual_page_and_never_uses_total_page_count():
    result = ReasoningEngine.process(
        "What rules apply to evacuation?",
        retrieval_context={
            "hits": [
                {
                    "id": "guide_chunk_0",
                    "text": "Response teams must verify evacuation routes.",
                    "score": 0.9,
                    "metadata": {
                        "title": "guide.pdf",
                        "document_id": "guide",
                        "chunk_id": "guide_chunk_0",
                        "page_number": 2,
                        "pages": 12,
                        "start_char": 8,
                        "end_char": 52,
                        "chunk_index": 0,
                        "embedding_provider": "sentence_transformers",
                        "embedding_model": "BAAI/bge-small-en-v1.5",
                        "embedding_dimension": 384,
                    },
                }
            ],
            "context": "",
        },
    )

    evidence = result["evidence"][0]
    rule = result["sop_rules"][0]
    assert evidence["page"] == evidence["page_number"] == 2
    assert evidence["page_status"] == "known"
    assert evidence["document_id"] == "guide"
    assert evidence["chunk_id"] == "guide_chunk_0"
    assert evidence["start_char"] == 8
    assert evidence["embedding_dimension"] == 384
    assert rule["page"] == 2
    assert rule["page_status"] == "known"


def test_reasoning_marks_legacy_pdf_page_unknown_instead_of_using_page_count():
    result = ReasoningEngine.process(
        "What rules apply to evacuation?",
        retrieval_context={
            "hits": [
                {
                    "text": "Response teams must verify evacuation routes.",
                    "score": 0.9,
                    "metadata": {
                        "title": "legacy.pdf",
                        "pages": 12,
                    },
                }
            ],
            "context": "",
        },
    )

    assert result["evidence"][0]["page"] is None
    assert result["evidence"][0]["page_status"] == "legacy_page_unknown"
    assert result["sop_rules"][0]["page"] is None
    assert result["sop_rules"][0]["page_status"] == "legacy_page_unknown"
