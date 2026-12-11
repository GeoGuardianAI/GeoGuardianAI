import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.rescue.main as main
from ai.api import chat
from backend.rescue.main import (
    DEFAULT_CORS_ORIGINS,
    app,
    cors_origins_from_environment,
    unexpected_exception_handler,
)


client = TestClient(app)


def test_project_environment_load_uses_absolute_root_without_overriding(
    monkeypatch, tmp_path
):
    load_calls = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        main,
        "load_dotenv",
        lambda *, dotenv_path, override: load_calls.append((dotenv_path, override)),
    )

    main.load_project_environment()

    assert load_calls == [
        (Path(main.__file__).resolve().parents[2] / ".env", False)
    ]


def test_unexpected_api_errors_are_sanitized_and_logged(caplog):
    test_app = FastAPI()
    test_app.add_exception_handler(Exception, unexpected_exception_handler)

    @test_app.get("/failure")
    def fail():
        raise RuntimeError("internal detail at C:\\private\\diagnostic.txt")

    caplog.set_level(logging.ERROR)
    response = TestClient(test_app, raise_server_exceptions=False).get("/failure")

    assert response.status_code == 500
    assert response.json() == {
        "detail": "An unexpected error occurred. Please try again later."
    }
    assert "C:\\private\\diagnostic.txt" not in response.text
    assert "C:\\private\\diagnostic.txt" in caplog.text


def test_request_validation_still_returns_http_422():
    response = client.post("/chat", json={"query": "status update"})

    assert response.status_code == 422


def test_cors_preflight_allows_local_frontend_and_rejects_unknown_origin():
    allowed = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    rejected = client.options(
        "/health",
        headers={
            "Origin": "https://untrusted.example",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert rejected.status_code == 400
    assert "access-control-allow-origin" not in rejected.headers


def test_cors_origins_are_configurable_and_wildcards_are_rejected(monkeypatch):
    monkeypatch.delenv("GEOGUARDIAN_CORS_ORIGINS", raising=False)
    assert cors_origins_from_environment() == list(DEFAULT_CORS_ORIGINS)

    monkeypatch.setenv(
        "GEOGUARDIAN_CORS_ORIGINS",
        "https://operations.example/, http://localhost:5173",
    )
    assert cors_origins_from_environment() == [
        "https://operations.example",
        "http://localhost:5173",
    ]

    monkeypatch.setenv("GEOGUARDIAN_CORS_ORIGINS", "https://*.example")
    with pytest.raises(RuntimeError, match="wildcard"):
        cors_origins_from_environment()


def test_metrics_include_aggregate_counts_without_document_metadata(monkeypatch):
    documents = [
        {
            "metadata": {
                "title": "Private-response-plan.pdf",
                "state": "Confidential Region",
                "district": "Restricted District",
            }
        },
        {
            "metadata": {
                "title": "Private-response-plan.pdf",
                "state": "Confidential Region",
                "district": "Restricted District",
            }
        },
    ]
    monkeypatch.setattr(
        chat,
        "get_orchestrator",
        lambda: SimpleNamespace(db=SimpleNamespace(documents=documents)),
    )

    response = client.get("/monitoring/metrics")

    assert response.status_code == 200
    body = response.json()
    assert body["indexed_documents_count"] == 1
    assert body["total_chunks_count"] == 2
    assert body["metrics_source"] == "local_json_index_plus_simulated_placeholders"
    assert body["system_health"] == "not_assessed"
    assert body["hardware_simulation"]["source"] == "simulated_random_and_fixed_values"
    assert body["performance_averages"]["source"] == "fixed_placeholder_values"
    assert "indexed_documents" not in body
    assert "Healthy" not in response.text
    for private_value in (
        "Private-response-plan.pdf",
        "Confidential Region",
        "Restricted District",
    ):
        assert private_value not in response.text


def test_metrics_internal_errors_are_sanitized_and_logged(monkeypatch, caplog):
    def fail():
        raise RuntimeError("database path C:\\private\\rag-index.sqlite")

    monkeypatch.setattr(chat, "get_orchestrator", fail)
    caplog.set_level(logging.ERROR)

    response = client.get("/monitoring/metrics")

    assert response.status_code == 500
    assert response.json() == {
        "detail": "AI service metrics are temporarily unavailable."
    }
    assert "C:\\private\\rag-index.sqlite" not in response.text
    assert "C:\\private\\rag-index.sqlite" in caplog.text
