import logging
import os
import tempfile
import time
import uuid
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from ai.api.upload import get_orchestrator
from ai.memory_service.conversation import SESSION_ID_PATTERN
from ai.report_service.generator import ReportCompiler
from ai.speech_service.whisper import WhisperSpeechTranscriber


router = APIRouter()
logger = logging.getLogger(__name__)
# The orchestrator owns shared in-memory session/cache state and a single local model.
_PROCESS_QUERY_LOCK = Lock()
DEFAULT_MAX_SPEECH_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024
SPEECH_UPLOAD_CHUNK_SIZE = 64 * 1024
ALLOWED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm"}


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=10000)
    session_id: str = Field(..., min_length=36, max_length=36, pattern=SESSION_ID_PATTERN)
    search_mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    knowledge_scope: Optional[
        Literal["general", "selected_document", "all_documents"]
    ] = None
    filters: Optional[Dict[str, Any]] = None
    target_lang: Optional[str] = "en"
    model_choice: Optional[str] = "Qwen 3.5 4B (Ollama)"
    incident: Optional[Dict[str, Any]] = None

    @field_validator("query")
    @classmethod
    def require_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty or whitespace-only")
        return value

    @model_validator(mode="after")
    def validate_knowledge_scope(self) -> "ChatRequest":
        document_id = (
            self.filters.get("document_id")
            if isinstance(self.filters, dict)
            else None
        )
        if self.knowledge_scope == "selected_document" and (
            not isinstance(document_id, str) or not document_id.strip()
        ):
            raise ValueError("selected_document scope requires a document_id filter.")
        if self.knowledge_scope == "general" and document_id:
            raise ValueError("general scope cannot include a document_id filter.")
        if self.knowledge_scope == "all_documents" and document_id:
            raise ValueError("all_documents scope cannot include a document_id filter.")
        return self


class AskAIRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=10000)
    search_mode: Literal["hybrid", "vector", "keyword"] = "hybrid"
    filters: Optional[Dict[str, Any]] = None
    model_choice: Optional[str] = "Qwen 3.5 4B (Ollama)"

    @field_validator("query")
    @classmethod
    def require_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be empty or whitespace-only")
        return value


class SummarizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=100000)
    length: Literal["short", "medium", "long"] = "short"

    @field_validator("text")
    @classmethod
    def require_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be empty or whitespace-only")
        return value


class TranslateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=100000)
    target_lang: str = Field(..., min_length=1, max_length=32)

    @field_validator("text")
    @classmethod
    def require_non_whitespace_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be empty or whitespace-only")
        return value

    @field_validator("target_lang")
    @classmethod
    def require_non_whitespace_language(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("target_lang must not be empty or whitespace-only")
        return value


class ReportRequest(BaseModel):
    disaster_type: str = Field(..., min_length=1, max_length=100)
    location: str = Field(..., min_length=1, max_length=200)
    severity: str = Field(..., min_length=1, max_length=100)
    recommendations: List[str] = Field(..., min_length=1, max_length=50)
    evidence: str = Field(..., min_length=1, max_length=100000)
    format: Literal["markdown", "html"] = "markdown"

    @field_validator("disaster_type", "location", "severity", "evidence")
    @classmethod
    def require_non_whitespace_field(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty or whitespace-only")
        return value

    @field_validator("recommendations")
    @classmethod
    def require_non_empty_recommendations(cls, value: List[str]) -> List[str]:
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("recommendations must contain non-empty strings")
        return value


def _process_query_serialized(orchestrator: Any, **kwargs: Any) -> Dict[str, Any]:
    with _PROCESS_QUERY_LOCK:
        return orchestrator.process_query(**kwargs)


def _max_speech_upload_size() -> int:
    raw_value = os.getenv(
        "GEOGUARDIAN_MAX_SPEECH_UPLOAD_SIZE_BYTES",
        str(DEFAULT_MAX_SPEECH_UPLOAD_SIZE_BYTES),
    )
    try:
        max_size = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(
            "GEOGUARDIAN_MAX_SPEECH_UPLOAD_SIZE_BYTES must be a positive integer."
        ) from exc
    if max_size <= 0:
        raise RuntimeError(
            "GEOGUARDIAN_MAX_SPEECH_UPLOAD_SIZE_BYTES must be a positive integer."
        )
    return max_size


async def _save_speech_upload(file: UploadFile, extension: str, max_size: int) -> str:
    temp_dir = Path(tempfile.gettempdir()) / "geoguardian_speech"
    temp_dir.mkdir(parents=True, exist_ok=True)
    file_path = temp_dir / f"{uuid.uuid4().hex}{extension}"
    total_size = 0
    try:
        with file_path.open("xb") as destination:
            while chunk := await file.read(SPEECH_UPLOAD_CHUNK_SIZE):
                total_size += len(chunk)
                if total_size > max_size:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Audio upload exceeds the maximum size of {max_size} bytes.",
                    )
                destination.write(chunk)
    except Exception:
        file_path.unlink(missing_ok=True)
        raise

    if total_size == 0:
        file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded audio file is empty.",
        )
    return str(file_path)


@router.post("/chat")
async def chat_endpoint(req: ChatRequest):
    """Main conversation endpoint with RAG pipelines, guardrails, evaluations, and memory."""
    try:
        orch = get_orchestrator()
        return await run_in_threadpool(
            _process_query_serialized,
            orch,
            query=req.query,
            session_id=req.session_id,
            search_mode=req.search_mode,
            knowledge_scope=req.knowledge_scope,
            filters=req.filters,
            target_lang=req.target_lang,
            model_choice=req.model_choice,
            incident=req.incident,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while processing AI chat request")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Chat processing failed.",
        ) from exc


@router.post("/ask-ai")
async def ask_ai_endpoint(req: AskAIRequest):
    """Standard QA endpoint without maintaining memory."""
    orch = None
    session_id = str(uuid.uuid4())
    try:
        orch = get_orchestrator()
        result = await run_in_threadpool(
            _process_query_serialized,
            orch,
            query=req.query,
            session_id=session_id,
            search_mode=req.search_mode,
            knowledge_scope="all_documents",
            filters=req.filters,
            model_choice=req.model_choice,
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while processing AI QA request")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="AI request processing failed.",
        ) from exc
    finally:
        if orch is not None:
            orch.memory.clear_session(session_id)


@router.post("/summarize")
async def summarize_endpoint(req: SummarizeRequest):
    """Summarization endpoint for disaster briefings."""
    try:
        orch = get_orchestrator()
        prompt = f"Provide a {req.length} summary of this text:\n\n{req.text}"
        summary, provider = orch.llm.generate_response_with_status(
            prompt,
            context="Text summarizer task.",
            use_local_knowledge_assistant=False,
        )
        return {"summary": summary, "generation_provider": provider}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while summarizing text")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Summarization failed.",
        ) from exc


@router.post("/translate")
async def translate_endpoint(req: TranslateRequest):
    """Apply the configured dictionary fallback and identify its provenance."""
    try:
        orch = get_orchestrator()
        translated, provider = orch.translator.translate_with_status(
            req.text,
            req.target_lang,
        )
        return {
            "translated_text": translated,
            "target_lang": req.target_lang,
            "translation_provider": provider,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while translating text")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Translation failed.",
        ) from exc


@router.post("/speech")
async def speech_endpoint(
    file: UploadFile = File(...),
    session_id: str = Form(..., min_length=36, max_length=36, pattern=SESSION_ID_PATTERN),
    search_mode: Literal["hybrid", "vector", "keyword"] = Form("hybrid"),
    target_lang: str = Form("en", min_length=1, max_length=32),
    model_choice: str = Form("Qwen 3.5 4B (Ollama)", min_length=1, max_length=128),
):
    """Transcribe a bounded audio upload and pass it to the chat orchestrator."""
    file_path = None
    try:
        original_filename = file.filename or ""
        extension = Path(original_filename.replace("\\", "/")).suffix.lower()
        if extension not in ALLOWED_AUDIO_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Unsupported audio file type.",
            )

        file_path = await _save_speech_upload(
            file,
            extension,
            _max_speech_upload_size(),
        )
        transcriber = WhisperSpeechTranscriber()
        query_text = transcriber.transcribe(file_path)
        if not isinstance(query_text, str) or not query_text.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="No speech could be transcribed from the uploaded audio.",
            )

        orch = get_orchestrator()
        result = await run_in_threadpool(
            _process_query_serialized,
            orch,
            query=query_text,
            session_id=session_id,
            search_mode=search_mode,
            knowledge_scope="general",
            target_lang=target_lang,
            model_choice=model_choice,
        )
        result["transcribed_query"] = query_text
        result["transcription_provider"] = transcriber.last_provider
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while processing speech request")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Speech processing failed.",
        ) from exc
    finally:
        if file_path is not None:
            try:
                os.remove(file_path)
            except FileNotFoundError:
                pass
        await file.close()


@router.post("/generate-report")
async def generate_report_endpoint(req: ReportRequest):
    """Create and return a downloadable markdown or HTML situation report."""
    try:
        report_data = {
            "disaster_type": req.disaster_type,
            "location": req.location,
            "severity": req.severity,
            "status": "Not provided",
            "recommendations": req.recommendations,
            "evidence": req.evidence,
        }
        report_content = ReportCompiler.compile_report(
            report_data,
            format_type=req.format,
        )
        extension = "md" if req.format == "markdown" else "html"
        return {
            "report_content": report_content,
            "format": req.format,
            "filename": f"GeoGuardian_Report_{uuid.uuid4().hex}.{extension}",
            "generation_method": "static_template",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Unexpected error while generating report")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Report generation failed.",
        ) from exc


@router.get("/monitoring/metrics")
async def monitoring_metrics():
    """
    Exposes system statistics, module latencies, document stats, and simulated usage metrics.
    """
    try:
        orch = get_orchestrator()
        indexed_docs = len(set(doc["metadata"].get("title", "") for doc in orch.db.documents))
        total_chunks = len(orch.db.documents)
        
        # These values are placeholders, not measurements from this host.
        import random
        cpu_load = round(random.uniform(15.0, 42.0), 1)
        gpu_load = round(random.uniform(5.0, 68.0), 1)
        gpu_mem = round(random.uniform(1.2, 5.8), 2)
        
        # These averages are fixed placeholders, not observed performance.
        avg_groundedness = 95.5
        avg_latency = 320.0
        
        return {
            "indexed_documents_count": indexed_docs,
            "total_chunks_count": total_chunks,
            "metrics_source": (
                f"{getattr(orch.db, 'storage_backend', 'local_json')}_index_plus_"
                "simulated_placeholders"
            ),
            "system_health": "not_assessed",
            "hardware_simulation": {
                "cpu_utilization_percent": cpu_load,
                "gpu_utilization_percent": gpu_load,
                "gpu_memory_used_gb": gpu_mem,
                "gpu_memory_total_gb": 16.0,
                "source": "simulated_random_and_fixed_values"
            },
            "performance_averages": {
                "response_time_ms": avg_latency,
                "groundedness_percent": avg_groundedness,
                "cache_hit_rate": "15%",
                "source": "fixed_placeholder_values"
            }
        }
    except Exception as exc:
        logger.exception("Unexpected error while collecting AI service metrics")
        raise HTTPException(
            status_code=500,
            detail="AI service metrics are temporarily unavailable.",
        ) from exc
