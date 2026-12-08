from types import SimpleNamespace

import httpx
import pytest
from google.genai import errors as genai_errors

from ai.llm_service import llama
from ai.llm_service.llama import LLMModelManager


_TEST_API_KEY = "synthetic-gemini-key-for-redaction-test"
_SAFE_GENERAL_RESPONSE = (
    "Provider unavailable: the configured Gemini provider did not respond."
)


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", _TEST_API_KEY)
    monkeypatch.delenv("GEMINI_MAX_OUTPUT_TOKENS", raising=False)
    instance = LLMModelManager()

    return instance


def _install_client(
    monkeypatch, response=None, error=None, errors=None, observed=None
):
    if observed is None:
        observed = {}

    class FakeInteractions:
        def create(self, **kwargs):
            observed.update(kwargs)
            observed["request_count"] = observed.get("request_count", 0) + 1
            next_error = errors.pop(0) if errors else error
            if next_error is not None:
                raise next_error
            return response

    class FakeClient:
        def __init__(self, *, api_key):
            observed["api_key_was_set"] = bool(api_key)
            self.interactions = FakeInteractions()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(llama.genai, "Client", FakeClient)
    return observed


def _run_generation(manager, query="A general question"):
    return manager.generate_response_with_status(
        query,
        "",
        allow_context_fallback=False,
        use_local_knowledge_assistant=False,
    )


def test_gemini_interactions_success_uses_expected_model_and_config(
    manager, monkeypatch
):
    observed = _install_client(
        monkeypatch,
        response=SimpleNamespace(output_text="Gemini response"),
    )
    prompt = "System: Tactical Copilot\nUser: Follow-up question"

    response = manager.call_gemini(prompt)

    assert response == "Gemini response"
    assert observed["api_key_was_set"] is True
    assert observed["model"] == "models/gemini-3.8-flash"
    assert observed["input"] == prompt
    assert observed["generation_config"] == {
        "max_output_tokens": 4096,
        "thinking_level": "medium",
    }
    assert observed["store"] is False
    assert "tools" not in observed


def test_empty_gemini_interaction_falls_back_to_safe_response(
    manager, monkeypatch, caplog
):
    _install_client(monkeypatch, response=SimpleNamespace(output_text=""))

    with caplog.at_level("WARNING", logger="ai.llm_service.llama"):
        response, provider = _run_generation(manager)

    assert "Gemini response structure was unexpected" in caplog.text
    assert response == _SAFE_GENERAL_RESPONSE
    assert provider == "provider_unavailable"


def test_gemini_api_error_logs_status_without_exposing_key_or_url(
    manager, monkeypatch, caplog
):
    error = genai_errors.APIError(
        403,
        {
            "error": {
                "message": (
                    f"Invalid API key {_TEST_API_KEY} at "
                    "https://example.invalid/rejected"
                )
            }
        },
    )
    _install_client(monkeypatch, error=error)

    with caplog.at_level("WARNING", logger="ai.llm_service.llama"):
        response, provider = _run_generation(manager)

    assert "Gemini API request failed (attempt=1/3, status=403" in caplog.text
    assert _TEST_API_KEY not in caplog.text
    assert "example.invalid" not in caplog.text
    assert response == _SAFE_GENERAL_RESPONSE
    assert _TEST_API_KEY not in response
    assert provider == "provider_unavailable"


def test_gemini_network_error_is_distinct_and_redacted(
    manager, monkeypatch, caplog
):
    error = httpx.ConnectError(
        f"connection failed for {_TEST_API_KEY}",
        request=httpx.Request(
            "POST",
            f"https://example.invalid/interactions?key={_TEST_API_KEY}",
        ),
    )
    _install_client(monkeypatch, error=error)

    with caplog.at_level("WARNING", logger="ai.llm_service.llama"):
        response, provider = _run_generation(manager)

    assert "Gemini network request failed (ConnectError, attempt=3/3" in caplog.text
    assert "status=unknown" in caplog.text
    assert _TEST_API_KEY not in caplog.text
    assert "example.invalid" not in caplog.text
    assert "connection failed" not in caplog.text
    assert response == _SAFE_GENERAL_RESPONSE
    assert provider == "provider_unavailable"


def test_gemini_server_error_logs_status_and_redacted_provider_message(
    manager, monkeypatch, caplog
):
    user_prompt = "Sensitive incident details 4321"
    provider_message = (
        "The service is experiencing high demand. "
        f"API key={_TEST_API_KEY}; "
        '"Authorization": "Bearer synthetic-auth-secret"; '
        f"Request URL: https://example.invalid/interactions?key={_TEST_API_KEY}; "
        f"User prompt: {user_prompt}"
    )
    error = genai_errors.ServerError(
        503,
        {"error": {"message": provider_message}},
    )
    _install_client(monkeypatch, errors=[error, error, error])
    monkeypatch.setattr(llama.time, "sleep", lambda _delay: None)
    monkeypatch.setattr(llama.random, "uniform", lambda _minimum, maximum: maximum)

    with caplog.at_level("WARNING", logger="ai.llm_service.llama"):
        response, provider = _run_generation(manager, query=user_prompt)

    assert "attempt=3/3" in caplog.text
    assert "status=503" in caplog.text
    assert "The service is experiencing high demand" in caplog.text
    assert _TEST_API_KEY not in caplog.text
    assert "synthetic-auth-secret" not in caplog.text
    assert "example.invalid" not in caplog.text
    assert user_prompt not in caplog.text
    assert response == _SAFE_GENERAL_RESPONSE
    assert provider == "provider_unavailable"


def test_gemini_retries_503_then_returns_success(manager, monkeypatch):
    observed = {}
    delays = []
    _install_client(
        monkeypatch,
        response=SimpleNamespace(output_text="Gemini response"),
        errors=[
            genai_errors.APIError(503, {"error": {"message": "high demand"}}),
            None,
        ],
        observed=observed,
    )
    monkeypatch.setattr(llama.time, "sleep", delays.append)
    monkeypatch.setattr(llama.random, "uniform", lambda _minimum, maximum: maximum)

    response, provider = _run_generation(manager)

    assert response == "Gemini response"
    assert provider == "gemini_api"
    assert observed["request_count"] == 2
    assert delays == [0.5]


def test_gemini_retries_transient_network_error(manager, monkeypatch):
    observed = {}
    delays = []
    network_error = httpx.ConnectError(
        "temporary connection failure",
        request=httpx.Request("POST", "https://example.invalid/interactions"),
    )
    _install_client(
        monkeypatch,
        response=SimpleNamespace(output_text="Gemini response"),
        errors=[network_error, None],
        observed=observed,
    )
    monkeypatch.setattr(llama.time, "sleep", delays.append)
    monkeypatch.setattr(llama.random, "uniform", lambda _minimum, maximum: maximum)

    response, provider = _run_generation(manager)

    assert response == "Gemini response"
    assert provider == "gemini_api"
    assert observed["request_count"] == 2
    assert delays == [0.5]


def test_gemini_stops_after_three_503_attempts_and_returns_unavailable(
    manager, monkeypatch
):
    observed = {}
    delays = []
    service_unavailable = genai_errors.APIError(
        503, {"error": {"message": f"request for {_TEST_API_KEY} failed"}}
    )
    _install_client(
        monkeypatch,
        errors=[service_unavailable, service_unavailable, service_unavailable],
        observed=observed,
    )
    monkeypatch.setattr(llama.time, "sleep", delays.append)
    monkeypatch.setattr(llama.random, "uniform", lambda _minimum, maximum: maximum)

    response, provider = _run_generation(manager)

    assert response == _SAFE_GENERAL_RESPONSE
    assert provider == "provider_unavailable"
    assert observed["request_count"] == 3
    assert delays == [0.5, 1.0]


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_gemini_does_not_retry_permanent_api_errors(
    manager, monkeypatch, status_code
):
    observed = {}
    delays = []
    _install_client(
        monkeypatch,
        error=genai_errors.APIError(
            status_code,
            {"error": {"message": f"request contained {_TEST_API_KEY}"}},
        ),
        observed=observed,
    )
    monkeypatch.setattr(llama.time, "sleep", delays.append)

    response, provider = _run_generation(manager)

    assert response == _SAFE_GENERAL_RESPONSE
    assert provider == "provider_unavailable"
    assert observed["request_count"] == 1
    assert delays == []


def test_gemini_output_token_limit_is_configurable(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "local")
    monkeypatch.setenv("GEMINI_MAX_OUTPUT_TOKENS", "2048")

    manager = LLMModelManager()

    assert manager.gemini_max_output_tokens == 2048
