import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai.api import chat as chat_api
from ai.memory_service.conversation import ConversationMemoryManager


SESSION_A = "123e4567-e89b-42d3-a456-426614174000"
SESSION_B = "123e4567-e89b-42d3-a456-426614174001"


class StubOrchestrator:
    def __init__(self):
        self.memory = ConversationMemoryManager()
        self.session_ids = []

    def process_query(self, query, session_id, **_kwargs):
        self.session_ids.append(session_id)
        history = self.memory.get_history(session_id)
        prior_messages = " | ".join(message["content"] for message in history)
        response = f"Response to {query}. Prior conversation: {prior_messages}"
        self.memory.add_message(session_id, "user", query)
        self.memory.add_message(session_id, "assistant", response)
        return {"response": response}


@pytest.fixture
def chat_client(monkeypatch):
    orchestrator = StubOrchestrator()
    monkeypatch.setattr(chat_api, "get_orchestrator", lambda: orchestrator)
    app = FastAPI()
    app.include_router(chat_api.router)
    with TestClient(app) as client:
        yield client, orchestrator


def test_chat_requires_a_valid_session_id(chat_client):
    client, orchestrator = chat_client

    missing_session = client.post("/chat", json={"query": "hello"})
    invalid_session = client.post(
        "/chat",
        json={"query": "hello", "session_id": "default_session"},
    )

    assert missing_session.status_code == 422
    assert invalid_session.status_code == 422
    assert orchestrator.session_ids == []


def test_chat_keeps_histories_and_responses_isolated_by_session(chat_client):
    client, _orchestrator = chat_client

    first_a = client.post(
        "/chat",
        json={"query": "alpha message", "session_id": SESSION_A},
    )
    first_b = client.post(
        "/chat",
        json={"query": "bravo message", "session_id": SESSION_B},
    )
    second_a = client.post(
        "/chat",
        json={"query": "follow-up", "session_id": SESSION_A},
    )

    assert first_a.status_code == first_b.status_code == second_a.status_code == 200
    assert "Prior conversation: " in first_a.json()["response"]
    assert "alpha message" not in first_b.json()["response"]
    assert "bravo message" not in second_a.json()["response"]
    assert "alpha message" in second_a.json()["response"]
    assert "session_id" not in second_a.json()


def test_conversation_memory_rejects_invalid_ids_and_isolates_messages():
    memory = ConversationMemoryManager()
    memory.add_message(SESSION_A, "user", "private message")

    assert memory.get_history(SESSION_B) == []
    assert memory.get_history(SESSION_A) == [
        {"role": "user", "content": "private message"}
    ]
    with pytest.raises(ValueError, match="canonical UUID v4"):
        memory.get_history("default_session")


def test_speech_requires_and_uses_the_callers_session_id(chat_client, monkeypatch):
    client, orchestrator = chat_client

    missing_session = client.post(
        "/speech",
        files={"file": ("voice.wav", b"audio", "audio/wav")},
    )
    assert missing_session.status_code == 422

    async def save_upload(*_args, **_kwargs):
        return "temporary-session-test.wav"

    monkeypatch.setattr(chat_api, "_save_speech_upload", save_upload)
    monkeypatch.setattr(
        chat_api.WhisperSpeechTranscriber,
        "transcribe",
        lambda _self, _path: "spoken query",
    )
    response = client.post(
        "/speech",
        data={"session_id": SESSION_A},
        files={"file": ("voice.wav", b"audio", "audio/wav")},
    )

    assert response.status_code == 200
    assert response.json()["transcribed_query"] == "spoken query"
    assert response.json()["transcription_provider"] == "unknown"
    assert orchestrator.session_ids == [SESSION_A]


def test_ask_ai_uses_and_clears_a_unique_request_session(chat_client):
    client, orchestrator = chat_client

    first = client.post("/ask-ai", json={"query": "first request"})
    second = client.post("/ask-ai", json={"query": "second request"})

    assert first.status_code == second.status_code == 200
    assert len(orchestrator.session_ids) == 2
    assert orchestrator.session_ids[0] != orchestrator.session_ids[1]
    assert all(memory == [] for memory in (
        orchestrator.memory.get_history(session_id)
        for session_id in orchestrator.session_ids
    ))
