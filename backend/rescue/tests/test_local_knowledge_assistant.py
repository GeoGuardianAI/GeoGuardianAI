import pytest
from google.genai import errors as genai_errors

from ai.llm_service.local_knowledge import LocalKnowledgeAssistant
from ai.llm_service.llama import LLMModelManager


@pytest.mark.parametrize(
    ("query", "expected_guidance"),
    [
        ("What should I do during floods?", "higher ground"),
        ("What should I do during an earthquake?", "drop, cover, and hold on"),
        ("What should I do during fires?", "safest available exit"),
        ("What should I do during a landslide?", "get out of its path"),
        ("How do I stay safe during cyclones?", "evacuation orders"),
        ("How should my family prepare for a disaster?", "communication and meeting plan"),
        ("What should I do in an emergency response?", "Protect life and scene safety"),
        ("How should rescue teams coordinate?", "do not self-deploy"),
        ("How do I coordinate hospitals and shelters?", "Confirm facility status"),
        ("How should emergency resources be allocated?", "confirmed inventory"),
    ],
)
def test_local_knowledge_covers_disaster_management_topics(
    query, expected_guidance
):
    response = LocalKnowledgeAssistant().answer(query)

    assert expected_guidance in response
    assert "general safety guidance" in response
    assert "local emergency services" in response
    assert "General references:" in response


def test_out_of_scope_question_gets_an_honest_insufficient_answer():
    response = LocalKnowledgeAssistant().answer(
        "Which restaurant is open near the central station?"
    )

    assert "do not have enough information" in response
    assert "cannot verify live local conditions" in response
    assert "local emergency services" in response


def test_live_hospital_availability_is_not_invented():
    response = LocalKnowledgeAssistant().answer(
        "Which hospital is available near me right now?"
    )

    assert "cannot verify live" in response
    assert "no live hospital" in response
    assert "Hospital A" not in response


@pytest.mark.parametrize("api_key", [None, "configured-test-key"])
def test_ollama_is_default_and_gemini_is_not_used_implicitly(
    monkeypatch, api_key
):
    monkeypatch.delenv("GEOGUARDIAN_CHAT_PROVIDER", raising=False)
    if api_key is None:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("GEMINI_API_KEY", api_key)
    manager = LLMModelManager()

    monkeypatch.setattr(manager, "call_gemini", lambda *_args: pytest.fail(
        "Gemini must require explicit opt-in"
    ))
    monkeypatch.setattr(manager, "call_ollama", lambda _messages: "Original answer")

    response, provider = manager.generate_response_with_status(
        "Explain an unfamiliar engineering concept.",
        "",
        allow_context_fallback=False,
    )

    assert manager.chat_provider == "ollama"
    assert provider == "ollama_local"
    assert response == "Original answer"


def test_invalid_chat_provider_configuration_is_reported(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "unknown")

    with pytest.raises(RuntimeError, match="GEOGUARDIAN_CHAT_PROVIDER"):
        LLMModelManager()


def test_gemini_failure_falls_back_to_local_knowledge(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "configured-test-key")
    manager = LLMModelManager()

    def unavailable_gemini(_prompt):
        raise genai_errors.ServerError(
            503,
            {"error": {"message": "Service is experiencing high demand."}},
        )

    def unexpected_ollama_call(*_args, **_kwargs):
        pytest.fail("Tactical Copilot should not require Ollama as a Gemini fallback")

    monkeypatch.setattr(manager, "call_gemini", unavailable_gemini)
    monkeypatch.setattr(manager, "call_ollama", unexpected_ollama_call)

    response, provider = manager.generate_response_with_status(
        "How should I prepare for a cyclone?",
        "",
        allow_context_fallback=False,
        use_local_knowledge_assistant=True,
    )

    assert provider == "local_knowledge_fallback"
    assert "evacuation orders" in response


def test_gemini_is_reported_only_after_a_successful_response(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "configured-test-key")
    manager = LLMModelManager()
    monkeypatch.setattr(manager, "call_gemini", lambda _prompt: "Gemini response")

    response, provider = manager.generate_response_with_status(
        "What should I do during a flood?",
        "",
        allow_context_fallback=False,
        use_local_knowledge_assistant=True,
    )

    assert response == "Gemini response"
    assert provider == "gemini_api"


def test_local_knowledge_assistant_uses_recent_user_context_for_follow_up():
    response = LocalKnowledgeAssistant().answer(
        "What about next?",
        history=[
            {"role": "user", "content": "What should I do during an earthquake?"},
            {"role": "assistant", "content": "General earthquake guidance."},
        ],
    )

    assert "aftershocks" in response
