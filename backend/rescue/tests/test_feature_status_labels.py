from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai.api import chat as chat_api
from ai.llm_service.llama import LLMModelManager
from ai.speech_service.whisper import WhisperSpeechTranscriber
from ai.translation_service.nllb import NLLBTranslator
from backend.rescue.integrations.member1_detection.routes.heatmap import router as heatmap_router


def test_llm_response_reports_the_provider_used(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "gemini")
    manager = LLMModelManager()
    manager.gemini_key = "configured"
    monkeypatch.setattr(manager, "call_gemini", lambda _prompt: "Gemini response")

    text, provider = manager.generate_response_with_status(
        "Question",
        "Context",
        use_local_knowledge_assistant=True,
    )

    assert text == "Gemini response"
    assert provider == "gemini_api"


def test_llm_reports_rule_based_fallback_when_local_provider_is_unavailable(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "local")
    manager = LLMModelManager()

    def unavailable(_prompt):
        raise OSError("provider unavailable")

    monkeypatch.setattr(manager, "call_ollama", unavailable)
    text, provider = manager.generate_response_with_status(
        "Where are evacuation routes?",
        "Evacuation routes are published by the local authority.",
        use_local_knowledge_assistant=False,
    )

    assert provider == "rule_based_context_fallback"
    assert "Evacuation routes are published" in text


def test_translation_reports_dictionary_fallback_instead_of_nllb():
    translated, provider = NLLBTranslator().translate_with_status(
        "Evacuate immediately.",
        "hi",
    )

    assert translated == "तुरंत खाली करें."
    assert provider == "dictionary_substitution_fallback"


def test_speech_filename_trigger_is_reported_as_simulated():
    transcriber = WhisperSpeechTranscriber()

    transcript = transcriber.transcribe("flood_warning.wav")

    assert transcript == "What is the flood warning level?"
    assert transcriber.last_provider == "filename_triggered_simulation"


def test_translate_endpoint_includes_translation_provenance(monkeypatch):
    monkeypatch.setattr(
        chat_api,
        "get_orchestrator",
        lambda: SimpleNamespace(translator=NLLBTranslator()),
    )
    test_app = FastAPI()
    test_app.include_router(chat_api.router)

    with TestClient(test_app) as client:
        response = client.post(
            "/translate",
            json={"text": "Evacuate immediately.", "target_lang": "hi"},
        )

    assert response.status_code == 200
    assert response.json()["translation_provider"] == "dictionary_substitution_fallback"
    assert response.json()["translated_text"] == "तुरंत खाली करें."


def test_summarize_endpoint_includes_generation_provenance(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "ollama")
    manager = LLMModelManager()
    monkeypatch.setattr(manager, "call_ollama", lambda _prompt: "Local summary")
    monkeypatch.setattr(
        chat_api,
        "get_orchestrator",
        lambda: SimpleNamespace(llm=manager),
    )
    test_app = FastAPI()
    test_app.include_router(chat_api.router)

    with TestClient(test_app) as client:
        response = client.post(
            "/summarize",
            json={"text": "A supplied situation report."},
        )

    assert response.status_code == 200
    assert response.json() == {
        "summary": "Local summary",
        "generation_provider": "ollama_local",
    }


def test_detection_map_exposes_confidence_and_marks_legacy_risk_alias():
    incident = SimpleNamespace(
        coordinates=SimpleNamespace(lat=18.5, lng=73.8),
        incident_id="incident-1",
        confidence=0.82,
        disaster="Unclassified objects detected",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    test_app = FastAPI()
    test_app.state.repository = SimpleNamespace(list=lambda _limit: [incident])
    test_app.include_router(heatmap_router)

    with TestClient(test_app) as client:
        response = client.get("/heatmap")

    assert response.status_code == 200
    payload = response.json()
    properties = payload["features"][0]["properties"]
    assert payload["visualization"] == "individual_points_not_density_heatmap"
    assert properties["confidence"] == 0.82
    assert properties["risk"] == properties["confidence"]
    assert "model confidence, not risk" in properties["risk_field_note"]
