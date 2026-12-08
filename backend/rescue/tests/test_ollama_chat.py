import io
import json
import logging
import urllib.error

import pytest

from ai.llm_service.llama import (
    LLMModelManager,
    OllamaGenerationError,
    OllamaUnavailableError,
)


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.delenv("GEOGUARDIAN_CHAT_PROVIDER", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    for name in (
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "OLLAMA_TIMEOUT_SECONDS",
        "OLLAMA_NUM_CTX",
        "OLLAMA_NUM_PREDICT",
    ):
        monkeypatch.delenv(name, raising=False)
    return LLMModelManager()


def _install_response(monkeypatch, payload, observed=None):
    if observed is None:
        observed = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(payload).encode("utf-8")

    def fake_urlopen(request, timeout):
        observed["url"] = request.full_url
        observed["payload"] = json.loads(request.data.decode("utf-8"))
        observed["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr("ai.llm_service.llama.urllib.request.urlopen", fake_urlopen)
    return observed


def test_ollama_defaults_are_configurable_and_conservative(manager):
    assert manager.chat_provider == "ollama"
    assert manager.ollama_base_url == "http://localhost:11434"
    assert manager.ollama_model == "qwen3.5:4b"
    assert manager.ollama_timeout_seconds == 120
    assert manager.ollama_num_ctx == 4096
    assert manager.ollama_num_predict == 1024


def test_ollama_environment_overrides_are_used_in_the_request(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11435/")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:4b-test")
    monkeypatch.setenv("OLLAMA_TIMEOUT_SECONDS", "45")
    monkeypatch.setenv("OLLAMA_NUM_CTX", "2048")
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "128")
    manager = LLMModelManager()
    observed = _install_response(
        monkeypatch,
        {
            "done": True,
            "message": {"role": "assistant", "content": "Configured response."},
        },
    )

    assert manager.call_ollama("A prompt") == "Configured response."
    assert observed["url"] == "http://127.0.0.1:11435/api/chat"
    assert observed["payload"]["model"] == "qwen3.5:4b-test"
    assert observed["payload"]["options"]["num_ctx"] == 2048
    assert observed["payload"]["options"]["num_predict"] == 128
    assert observed["timeout"] == 45


def test_ollama_num_predict_accepts_the_safe_upper_bound(monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_PREDICT", "2048")

    manager = LLMModelManager()

    assert manager.ollama_num_predict == 2048


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OLLAMA_BASE_URL", "not-a-url"),
        ("OLLAMA_TIMEOUT_SECONDS", "0"),
        ("OLLAMA_NUM_CTX", "16384"),
        ("OLLAMA_NUM_PREDICT", "not-an-integer"),
        ("OLLAMA_NUM_PREDICT", "2049"),
    ],
)
def test_invalid_ollama_configuration_is_reported(monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    with pytest.raises(RuntimeError, match=name):
        LLMModelManager()


def test_chat_endpoint_sends_bounded_history_and_extracts_only_final_answer(
    manager,
    monkeypatch,
):
    observed = _install_response(
        monkeypatch,
        {
            "model": "qwen3.5:4b",
            "done": True,
            "message": {
                "role": "assistant",
                "thinking": "private trace from the separate field",
                "content": "<think>private embedded trace</think>\nA new answer.",
            },
        },
    )
    history = [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
    ]

    result = manager.generate_response_with_status(
        "Invent an original short story.",
        "",
        history=history,
        allow_context_fallback=False,
    )

    assert result == ("A new answer.", "ollama_local")
    assert observed["url"] == "http://localhost:11434/api/chat"
    assert observed["timeout"] == 120
    assert observed["payload"]["model"] == "qwen3.5:4b"
    assert observed["payload"]["stream"] is False
    assert observed["payload"]["think"] is False
    assert observed["payload"]["options"] == {
        "num_ctx": 4096,
        "num_predict": 1024,
        "temperature": 0.7,
    }
    assert observed["payload"]["messages"][-3:] == [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
        {"role": "user", "content": "Invent an original short story."},
    ]
    assert "tools" not in observed["payload"]
    assert "private" not in result[0]


def test_length_limited_completed_response_keeps_final_content_without_thinking(
    manager,
    monkeypatch,
):
    _install_response(
        monkeypatch,
        {
            "model": "qwen3.5:4b",
            "done": True,
            "done_reason": "length",
            "eval_count": 512,
            "message": {
                "role": "assistant",
                "thinking": "private thinking trace",
                "content": "The answer is complete enough to return.",
            },
        },
    )

    response, provider = manager.generate_response_with_status(
        "Explain a technical topic.",
        "",
        allow_context_fallback=False,
    )

    assert response == "The answer is complete enough to return."
    assert provider == "ollama_local"
    assert "private thinking trace" not in response


@pytest.mark.parametrize(
    ("payload", "expected_metadata"),
    [
        (
            {
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 123,
                "eval_count": 456,
                "message": {
                    "role": "assistant",
                    "thinking": "private thinking",
                    "content": "private answer",
                },
            },
            "done=True done_reason=stop prompt_eval_count=123 eval_count=456",
        ),
        (
            {
                "done": True,
                "done_reason": "length",
                "prompt_eval_count": 789,
                "eval_count": 1024,
                "message": {
                    "role": "assistant",
                    "thinking": "private thinking",
                    "content": "private answer",
                },
            },
            "done=True done_reason=length prompt_eval_count=789 eval_count=1024",
        ),
        (
            {
                "done": False,
                "done_reason": "stop",
                "prompt_eval_count": 10,
                "eval_count": 20,
                "message": {
                    "role": "assistant",
                    "content": "private partial answer",
                },
            },
            "done=False done_reason=stop prompt_eval_count=10 eval_count=20",
        ),
        (
            {
                "message": {
                    "role": "assistant",
                    "content": "private answer",
                },
            },
            "done=None done_reason=None prompt_eval_count=None eval_count=None",
        ),
    ],
)
def test_ollama_response_metadata_is_logged_without_response_content(
    manager,
    monkeypatch,
    caplog,
    payload,
    expected_metadata,
):
    _install_response(monkeypatch, payload)

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        if payload.get("done") is False:
            with pytest.raises(OllamaGenerationError, match="incomplete response"):
                manager.call_ollama("private user prompt")
        else:
            assert manager.call_ollama("private user prompt") == "private answer"

    assert expected_metadata in caplog.text
    metadata_records = [
        record
        for record in caplog.records
        if record.name == "uvicorn.error"
        and record.getMessage().startswith("Ollama response metadata:")
    ]
    assert len(metadata_records) == 1
    assert metadata_records[0].levelno == logging.INFO
    assert "private user prompt" not in caplog.text
    assert "private answer" not in caplog.text
    assert "private thinking" not in caplog.text


def test_generation_failure_logs_only_safe_diagnostic_metadata(
    manager,
    monkeypatch,
    caplog,
):
    _install_response(
        monkeypatch,
        {
            "done": False,
            "message": {
                "role": "assistant",
                "thinking": "private thinking trace",
                "content": "private generated content",
            },
        },
    )

    with caplog.at_level(logging.WARNING, logger="ai.llm_service.llama"):
        response, provider = manager.generate_response_with_status(
            "private user prompt",
            "",
            allow_context_fallback=False,
        )

    assert provider == "generation_error"
    assert "Generation error" in response
    assert "OllamaGenerationError" in caplog.text
    assert "reason=incomplete_response" in caplog.text
    assert "private" not in caplog.text


def test_general_generation_uses_history_for_follow_up_continuity(manager, monkeypatch):
    requests = []

    def fake_ollama(messages):
        requests.append(messages)
        return "A dynamically generated explanation."

    monkeypatch.setattr(manager, "call_ollama", fake_ollama)
    response, provider = manager.generate_response_with_status(
        "Expand on PulseNet's architecture.",
        "",
        history=[
            {"role": "user", "content": "Suggest a smart-city energy project."},
            {"role": "assistant", "content": "PulseNet is a city energy platform."},
        ],
        allow_context_fallback=False,
    )

    assert response == "A dynamically generated explanation."
    assert provider == "ollama_local"
    assert requests[0][1:] == [
        {"role": "user", "content": "Suggest a smart-city energy project."},
        {"role": "assistant", "content": "PulseNet is a city energy platform."},
        {"role": "user", "content": "Expand on PulseNet's architecture."},
    ]


def test_general_chat_prompt_prioritizes_and_completes_latest_request(manager, monkeypatch):
    requests = []
    monkeypatch.setattr(
        manager,
        "call_ollama",
        lambda messages: requests.append(messages) or "Answer",
    )

    manager.generate_response_with_status(
        "Explain PulseNet's architecture, modules, tables, and implementation steps.",
        "",
        history=[],
        allow_context_fallback=False,
    )

    system_prompt = requests[0][0]["content"].casefold()
    for instruction in (
        "prioritize the latest user request",
        "maintain topic and project continuity",
        "do not repeat previous explanations unless asked",
        "answer every part of the latest request in the order asked",
        "academic",
        "technical",
        "creative",
        "casual",
        "clear headings, numbered steps, and tables",
        "do not invent real-time conditions",
        "do not claim to have performed searches, executions, or real-world actions",
    ):
        assert instruction in system_prompt


def test_history_is_limited_by_count_and_total_characters(manager):
    history = [
        {"role": "user", "content": ("x" * 1500) + f" turn-{index}"}
        for index in range(20)
    ]

    messages = manager._bounded_history_messages(history)

    assert len(messages) <= 12
    assert sum(len(message["content"]) for message in messages) <= 6000
    assert messages[-1]["content"].endswith("turn-19")


def test_incomplete_thinking_block_is_rejected(manager, monkeypatch):
    _install_response(
        monkeypatch,
        {
            "done": True,
            "message": {"role": "assistant", "content": "<think>unfinished"},
        },
    )

    with pytest.raises(OllamaGenerationError, match="incomplete thinking"):
        manager.call_ollama("A prompt")


@pytest.mark.parametrize(
    "payload",
    [
        {"done": True, "message": {"role": "assistant", "content": ""}},
        {"done": True, "message": {"role": "assistant", "content": " "}},
        {"done": True, "message": {"role": "assistant", "content": "x"}},
        {"done": False, "message": {"role": "assistant", "content": "partial"}},
        {"done": True, "error": "model inference failed"},
    ],
)
def test_malformed_or_empty_ollama_responses_are_rejected(
    manager,
    monkeypatch,
    payload,
):
    if payload.get("message", {}).get("content") == "x":
        payload = {"unexpected": "shape"}
    _install_response(monkeypatch, payload)

    with pytest.raises(OllamaGenerationError):
        manager.call_ollama("A prompt")


def test_invalid_json_is_reported_as_generation_error(manager, monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b"{invalid json"

    monkeypatch.setattr(
        "ai.llm_service.llama.urllib.request.urlopen",
        lambda *_args, **_kwargs: FakeResponse(),
    )

    with pytest.raises(OllamaGenerationError, match="invalid response"):
        manager.call_ollama("A prompt")


def test_connection_and_model_missing_are_provider_unavailable(manager, monkeypatch):
    monkeypatch.setattr(
        "ai.llm_service.llama.urllib.request.urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            urllib.error.URLError("private connection detail")
        ),
    )
    with pytest.raises(OllamaUnavailableError):
        manager.call_ollama("A prompt")

    def missing_model(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            "http://localhost:11434/api/chat",
            404,
            "model missing",
            {},
            io.BytesIO(b"private model response"),
        )

    monkeypatch.setattr(
        "ai.llm_service.llama.urllib.request.urlopen",
        missing_model,
    )
    with pytest.raises(OllamaUnavailableError, match="model is missing"):
        manager.call_ollama("A prompt")


def test_unavailable_ollama_uses_only_applicable_disaster_fallback(manager, monkeypatch):
    def unavailable(_messages):
        raise OllamaUnavailableError("private service details")

    monkeypatch.setattr(manager, "call_ollama", unavailable)

    disaster_response, disaster_provider = manager.generate_response_with_status(
        "What should I do during a flood?",
        "",
        allow_context_fallback=False,
    )
    unrelated_response, unrelated_provider = manager.generate_response_with_status(
        "Explain a topic outside disaster management.",
        "",
        allow_context_fallback=False,
    )

    assert disaster_provider == "local_knowledge_fallback"
    assert "higher ground" in disaster_response
    assert unrelated_provider == "provider_unavailable"
    assert "Provider unavailable" in unrelated_response
    assert "private service details" not in unrelated_response


def test_generation_error_is_distinct_from_provider_unavailable(manager, monkeypatch):
    monkeypatch.setattr(
        manager,
        "call_ollama",
        lambda _messages: (_ for _ in ()).throw(
            OllamaGenerationError("private inference details")
        ),
    )

    response, provider = manager.generate_response_with_status(
        "Write an original poem.",
        "",
        allow_context_fallback=False,
    )

    assert provider == "generation_error"
    assert "Generation error" in response
    assert "private inference details" not in response


def test_gemini_requires_explicit_opt_in(manager, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    gemini_calls = []
    monkeypatch.setenv("GEOGUARDIAN_CHAT_PROVIDER", "gemini")
    manager = LLMModelManager()
    monkeypatch.setattr(
        manager,
        "call_gemini",
        lambda prompt: gemini_calls.append(prompt) or "Gemini answer",
    )
    monkeypatch.setattr(
        manager,
        "call_ollama",
        lambda _messages: pytest.fail("explicit Gemini selection must not switch to Ollama"),
    )

    response, provider = manager.generate_response_with_status(
        "A general question",
        "",
        allow_context_fallback=False,
    )

    assert (response, provider) == ("Gemini answer", "gemini_api")
    assert len(gemini_calls) == 1
