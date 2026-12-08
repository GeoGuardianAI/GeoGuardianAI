import hashlib
import logging
import os
import re
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path
from threading import RLock
from typing import Any, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel

from ai.document_service.cleaner import TextCleaner
from ai.document_service.chunker import DocumentChunker
from ai.document_service.intelligence import DocumentIntelligenceAgent
from ai.embedding_service.bge import (
    EmbeddingModelUnavailableError,
    EmbeddingStoreCompatibilityError,
)
from ai.document_service.status_store import (
    get_document_status,
    list_document_statuses,
    save_document_status,
)
from ai.orchestrator.orchestrator import GeoGuardianOrchestrator
from ai.vector_service.knowledge_graph import DisasterKnowledgeGraph


router = APIRouter()
logger = logging.getLogger(__name__)
orchestrator = None
DEFAULT_MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024
# This serializes duplicate check-and-index across requests in this process.
_UPLOAD_INDEX_LOCK = RLock()
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".png", ".jpg", ".jpeg"}
ALLOWED_CONTENT_TYPES = {
    ".pdf": {"application/pdf"},
    ".txt": {"text/plain"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
}


class DocumentStatus(BaseModel):
    document_id: str
    filename: str
    content_type: str
    status: str
    chunks_indexed: int = 0
    storage_backend: str = "local_json"
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimension: int | None = None
    error: str | None = None
    duplicate_of_document_id: str | None = None
    duplicate_of_filename: str | None = None
    duplicate_of_status: str | None = None
    graph_enrichment_status: str = "not_attempted"
    graph_enrichment_error: str | None = None
    created_at: str
    updated_at: str


def _ensure_graph_node(
    graph: DisasterKnowledgeGraph,
    node_id: str,
    label: str,
    properties: dict[str, Any],
) -> None:
    node = graph.nodes.get(node_id)
    if node is None:
        graph.add_node(node_id, label, properties)
        node = graph.nodes.get(node_id)
    if not node or node.get("label") != label:
        raise ValueError(f"{label} node creation failed")


def _enrich_knowledge_graph(
    graph: DisasterKnowledgeGraph,
    entities: dict[str, Any],
    district: Any,
) -> str:
    hospitals = entities.get("hospitals", [])
    roads = entities.get("roads", [])
    if not hospitals and not roads:
        return "skipped"

    district_name = (
        district.strip()
        if isinstance(district, str)
        and district.strip()
        and district.strip().casefold() != "unknown"
        else None
    )
    district_id = None
    if district_name:
        existing_district = next(
            (
                node_id
                for node_id, node in graph.nodes.items()
                if node.get("label", "").casefold() == "district"
                and str(node.get("properties", {}).get("name", "")).casefold()
                == district_name.casefold()
            ),
            None,
        )
        district_id = existing_district or f"Dist:{district_name}"
        _ensure_graph_node(
            graph,
            district_id,
            "District",
            {"name": district_name},
        )

    for hospital in hospitals:
        hospital_id = f"Hospital:{hospital.replace(' ', '')}"
        _ensure_graph_node(
            graph,
            hospital_id,
            "Hospital",
            {"name": hospital, "status": "Active"},
        )
        if district_id:
            graph.add_edge(hospital_id, district_id, "LOCATED_IN")

    for road in roads:
        road_id = f"Road:{road.replace(' ', '')}"
        _ensure_graph_node(
            graph,
            road_id,
            "Road",
            {"name": road, "status": "Active"},
        )
        if district_id:
            graph.add_edge(road_id, district_id, "CONNECTS")

    return "completed" if district_id else "partial"


def get_orchestrator():
    global orchestrator
    if orchestrator is None:
        orchestrator = GeoGuardianOrchestrator()
    return orchestrator


def _configured_max_upload_size() -> int:
    raw_value = os.getenv(
        "GEOGUARDIAN_MAX_UPLOAD_SIZE_BYTES",
        str(DEFAULT_MAX_UPLOAD_SIZE_BYTES),
    )
    try:
        max_size = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(
            "GEOGUARDIAN_MAX_UPLOAD_SIZE_BYTES must be a positive integer."
        ) from exc
    if max_size <= 0:
        raise RuntimeError(
            "GEOGUARDIAN_MAX_UPLOAD_SIZE_BYTES must be a positive integer."
        )
    return max_size


def _has_meaningful_text(text: str) -> bool:
    return isinstance(text, str) and any(character.isalnum() for character in text)


def _safe_filename(filename: str) -> str:
    normalized = filename.replace("\\", "/").rsplit("/", 1)[-1]
    safe = "".join(
        character
        for character in normalized
        if unicodedata.category(character) not in {"Cc", "Cf"}
    ).strip()
    return safe[:255] or "uploaded-document"


def _normalized_text_sha256(text: str) -> str:
    normalized = " ".join(TextCleaner.clean(text).split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _find_indexed_document_by_hash(
    orch: GeoGuardianOrchestrator,
    content_sha256: str,
) -> dict[str, str] | None:
    documents_by_id: dict[str, list[dict[str, Any]]] = {}
    for document in getattr(orch.db, "documents", []):
        if not isinstance(document, dict):
            continue
        metadata = document.get("metadata")
        if not isinstance(metadata, dict):
            continue
        document_id = metadata.get("document_id")
        if isinstance(document_id, str) and document_id.strip():
            documents_by_id.setdefault(document_id, []).append(document)

    statuses = {
        record["document_id"]: record
        for record in list_document_statuses()
        if isinstance(record.get("document_id"), str)
    }

    for document_id, chunks in documents_by_id.items():
        existing_status = statuses.get(document_id)
        if existing_status and existing_status.get("status") != "indexed":
            continue

        stored_hashes = {
            chunk["metadata"].get("content_sha256")
            for chunk in chunks
            if isinstance(chunk.get("metadata"), dict)
            and isinstance(chunk["metadata"].get("content_sha256"), str)
        }
        if stored_hashes == {content_sha256}:
            existing_text_hash = content_sha256
        elif len(stored_hashes) == 1 and re.fullmatch(
            r"[0-9a-f]{64}",
            next(iter(stored_hashes)),
        ):
            continue
        else:
            existing_text = orch.retriever.get_document_text(document_id)
            if not isinstance(existing_text, str) or not existing_text.strip():
                continue
            existing_text_hash = _normalized_text_sha256(existing_text)

        if existing_text_hash != content_sha256:
            continue

        metadata = chunks[0].get("metadata") or {}
        filename = next(
            (
                metadata.get(key)
                for key in ("filename", "source_file", "title")
                if isinstance(metadata.get(key), str) and metadata.get(key).strip()
            ),
            "Unknown filename",
        )
        return {
            "document_id": document_id,
            "filename": filename,
            "status": (
                existing_status.get("status", "indexed")
                if existing_status
                else "indexed"
            ),
        }
    return None


def _record_duplicate_upload(
    status_record: dict[str, Any],
    existing_document: dict[str, str],
) -> dict[str, Any]:
    updated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status_record.update(
        status="duplicate",
        chunks_indexed=0,
        duplicate_of_document_id=existing_document["document_id"],
        duplicate_of_filename=existing_document["filename"],
        duplicate_of_status=existing_document["status"],
        updated_at=updated_at,
    )
    save_document_status(status_record)
    return {
        "status": "duplicate",
        "document_id": status_record["document_id"],
        "filename": status_record["filename"],
        "chunks_indexed": 0,
        "storage_backend": status_record["storage_backend"],
        "duplicate_of_document_id": existing_document["document_id"],
        "duplicate_of_filename": existing_document["filename"],
        "duplicate_of_status": existing_document["status"],
    }


def _decode_text_file(file_path: str) -> str:
    try:
        with open(file_path, "r", encoding="utf-8-sig", errors="strict") as source:
            text = source.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded TXT file is not valid UTF-8 text.",
        ) from exc

    if any(
        unicodedata.category(character) == "Cc"
        and character not in "\n\r\t"
        for character in text
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded TXT file contains binary or unsupported control data.",
        )
    return text


def _extract_pdf(file_path: str) -> list[dict[str, Any]]:
    try:
        import pypdf
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF extraction is unavailable because pypdf is not installed.",
        ) from exc

    try:
        reader = pypdf.PdfReader(file_path, strict=True)
        if reader.is_encrypted:
            raise ValueError("encrypted PDFs are not supported.")
        pages = [
            {"page_number": page_number, "text": page.extract_text() or ""}
            for page_number, page in enumerate(reader.pages, start=1)
        ]
    except Exception as exc:
        logger.exception("PDF extraction failed for uploaded document")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded PDF is invalid or could not be text-extracted.",
        ) from exc

    if not any(_has_meaningful_text(page["text"]) for page in pages):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "The uploaded PDF contains no extractable text. "
                "Scanned PDFs are not processed with OCR."
            ),
        )
    return pages


def _validate_image_signature(file_path: str, extension: str) -> None:
    with open(file_path, "rb") as source:
        signature = source.read(8)
    valid = (
        signature.startswith(b"\x89PNG\r\n\x1a\n")
        if extension == ".png"
        else signature.startswith(b"\xff\xd8\xff")
    )
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded image content does not match its file extension.",
        )


async def _save_upload(file: UploadFile, extension: str, max_size: int) -> str:
    temp_dir = Path(tempfile.gettempdir()) / "geoguardian_uploads"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = temp_dir / f"{uuid.uuid4().hex}{extension}"
    total_size = 0

    try:
        with temporary_path.open("xb") as destination:
            while chunk := await file.read(UPLOAD_CHUNK_SIZE):
                total_size += len(chunk)
                if total_size > max_size:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Upload exceeds the maximum size of {max_size} bytes.",
                    )
                destination.write(chunk)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    if total_size == 0:
        temporary_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded file is empty.",
        )
    return str(temporary_path)


@router.post("/upload-document")
async def upload_document(
    file: UploadFile = File(...),
    disaster_type: Optional[str] = Form("Flood"),
    state: Optional[str] = Form("Maharashtra"),
    district: Optional[str] = Form(None),
):
    """Extract and index a supported document without fabricating its contents."""
    start_time = time.time()
    temporary_path = None
    orch = None
    document_id = uuid.uuid4().hex
    original_filename = _safe_filename(file.filename or "")
    extension = Path(original_filename).suffix.lower()
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    ocr_used = False
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    status_record = {
        "document_id": document_id,
        "filename": original_filename,
        "content_type": content_type,
        "status": "uploaded",
        "chunks_indexed": 0,
        "storage_backend": "local_json",
        "embedding_provider": None,
        "embedding_model": None,
        "embedding_dimension": None,
        "error": None,
        "duplicate_of_document_id": None,
        "duplicate_of_filename": None,
        "duplicate_of_status": None,
        "graph_enrichment_status": "not_attempted",
        "graph_enrichment_error": None,
        "created_at": created_at,
        "updated_at": created_at,
    }

    try:
        save_document_status(status_record)
        if extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Unsupported file type. Upload a PDF, TXT, PNG, JPG, or JPEG file.",
            )
        if content_type not in ALLOWED_CONTENT_TYPES[extension]:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="The uploaded content type does not match its file extension.",
            )

        max_size = _configured_max_upload_size()
        temporary_path = await _save_upload(file, extension, max_size)
        status_record.update(
            status="processing",
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        save_document_status(status_record)

        page_count = None
        if extension == ".txt":
            text = _decode_text_file(temporary_path)
            page_records = [{"page_number": None, "text": text}]
        elif extension == ".pdf":
            with open(temporary_path, "rb") as source:
                if b"%PDF-" not in source.read(1024):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="The uploaded file does not contain a valid PDF signature.",
                    )
            page_records = _extract_pdf(temporary_path)
            page_count = len(page_records)
        else:
            _validate_image_signature(temporary_path, extension)
            ocr_used = True
            try:
                from ai.document_service.easyocr_scanner import EasyOCRScanner

                text = EasyOCRScanner().scan_image(temporary_path)
            except ImportError as exc:
                logger.exception("OCR implementation is unavailable for uploaded image")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Image OCR is temporarily unavailable because no OCR implementation is configured.",
                ) from exc
            except Exception as exc:
                logger.exception("Image text extraction failed for uploaded document")
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Text extraction from the uploaded image failed.",
                ) from exc
            page_records = [{"page_number": None, "text": text}]

        if not any(_has_meaningful_text(page["text"]) for page in page_records):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded file contains no meaningful extractable text.",
            )

        cleaned_pages = [
            TextCleaner.clean(page["text"])
            for page in page_records
        ]
        if not any(_has_meaningful_text(text) for text in cleaned_pages):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded file contains no meaningful text after cleaning.",
            )

        cleaned_text = "\n".join(text for text in cleaned_pages if text)
        if extension == ".pdf":
            pages_to_chunk = [
                page
                for page, cleaned_page in zip(page_records, cleaned_pages)
                if _has_meaningful_text(cleaned_page)
            ]
        else:
            pages_to_chunk = [
                {"page_number": None, "text": cleaned_pages[0]}
            ]
        chunks = DocumentChunker.chunk_pages(
            pages_to_chunk
        )
        if not chunks:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded document did not produce any indexable text chunks.",
            )

        orch = get_orchestrator()
        storage_backend = getattr(orch.db, "storage_backend", "local_json")
        if status_record["storage_backend"] != storage_backend:
            status_record["storage_backend"] = storage_backend
            save_document_status(status_record)

        content_sha256 = _normalized_text_sha256(cleaned_text)
        with _UPLOAD_INDEX_LOCK:
            existing_document = _find_indexed_document_by_hash(
                orch,
                content_sha256,
            )
            if existing_document:
                return _record_duplicate_upload(status_record, existing_document)

        orch.embedder.initialize()
        embedding_provider = getattr(orch.embedder, "provider", "unknown")
        embedding_model = orch.embedder.embedding_model
        embedding_dimension = orch.embedder.embedding_dimension
        intel_res = DocumentIntelligenceAgent.extract_metadata_and_entities(cleaned_text)
        meta = intel_res["metadata"]
        entities = intel_res["entities"]

        if disaster_type:
            meta["disaster_type"] = disaster_type
        if state:
            meta["state"] = state
        if district and district.strip():
            meta["district"] = district.strip()
        meta["title"] = original_filename
        meta["source_file"] = original_filename
        meta["filename"] = original_filename
        meta["source"] = original_filename
        meta["document_id"] = document_id
        meta["storage_backend"] = storage_backend
        meta["embedding_provider"] = embedding_provider
        meta["embedding_model"] = embedding_model
        meta["embedding_dimension"] = embedding_dimension
        meta["content_sha256"] = content_sha256
        meta.pop("pages", None)
        if page_count is not None:
            meta["pages"] = page_count

        vectors = orch.embedder.get_embeddings(
            [chunk["content"] for chunk in chunks]
        )
        if len(vectors) != len(chunks):
            raise ValueError(
                "Embedding output count does not match the indexed chunk count."
            )

        with _UPLOAD_INDEX_LOCK:
            existing_document = _find_indexed_document_by_hash(
                orch,
                content_sha256,
            )
            if existing_document:
                return _record_duplicate_upload(status_record, existing_document)

            try:
                for chunk, vector in zip(chunks, vectors):
                    chunk_id = f"{document_id}_chunk_{chunk['chunk_id']}"
                    chunk_meta = dict(meta)
                    chunk_meta.update({
                        "chunk_id": chunk_id,
                        "chunk_index": chunk["chunk_index"],
                        "page_number": chunk["page_number"],
                        "start_char": chunk["start_char"],
                        "end_char": chunk["end_char"],
                        "page_status": (
                            "known"
                            if chunk["page_number"] is not None
                            else "document_only"
                        ),
                    })
                    orch.db.upsert(
                        chunk_id,
                        vector,
                        chunk["content"],
                        chunk_meta,
                    )
                status_record.update(
                    status="indexed",
                    chunks_indexed=len(chunks),
                    embedding_provider=embedding_provider,
                    embedding_model=embedding_model,
                    embedding_dimension=embedding_dimension,
                    updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                )
                save_document_status(status_record)
            except Exception:
                orch.db.delete_by_prefix(document_id)
                raise

        try:
            status_record["graph_enrichment_status"] = _enrich_knowledge_graph(
                orch.graph,
                entities,
                meta.get("district"),
            )
        except Exception:
            logger.exception(
                "Knowledge graph enrichment failed for indexed document %s",
                document_id,
            )
            status_record["graph_enrichment_status"] = "failed"
            status_record["graph_enrichment_error"] = (
                "Knowledge graph enrichment failed; document indexing succeeded."
            )
        status_record["updated_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()
        )
        save_document_status(status_record)

        elapsed_ms = (time.time() - start_time) * 1000
        return {
            "status": "success",
            "document_id": document_id,
            "filename": original_filename,
            "content_type": content_type,
            "chunks_indexed": len(chunks),
            "storage_backend": storage_backend,
            "embedding_provider": status_record["embedding_provider"],
            "embedding_model": status_record["embedding_model"],
            "embedding_dimension": status_record["embedding_dimension"],
            "metadata_extracted": meta,
            "entities_extracted": entities,
            "graph_enrichment_status": status_record["graph_enrichment_status"],
            "graph_enrichment_error": status_record["graph_enrichment_error"],
            "ocr_processed": ocr_used,
            "latency_ms": round(elapsed_ms, 2),
        }
    except HTTPException as exc:
        status_record.update(
            status="failed",
            error=str(exc.detail),
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        save_document_status(status_record)
        raise
    except (EmbeddingModelUnavailableError, EmbeddingStoreCompatibilityError) as exc:
        status_record.update(
            status="failed",
            embedding_provider=(
                "incompatible"
                if isinstance(exc, EmbeddingStoreCompatibilityError)
                else "unavailable"
            ),
            embedding_model=(
                orch.embedder.embedding_model
                if orch is not None
                else None
            ),
            error=str(exc),
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        save_document_status(status_record)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error while processing document upload")
        status_record.update(
            status="failed",
            error="Document processing or indexing failed.",
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        save_document_status(status_record)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document processing or indexing failed.",
        ) from exc
    finally:
        if temporary_path is not None:
            try:
                os.remove(temporary_path)
            except FileNotFoundError:
                pass
        await file.close()


@router.get("/documents", response_model=list[DocumentStatus])
async def list_documents():
    """List document statuses without exposing server-side storage paths."""
    try:
        return list_document_statuses()
    except Exception as exc:
        logger.exception("Unable to list document processing statuses")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document statuses are temporarily unavailable.",
        ) from exc


@router.get("/documents/{document_id}", response_model=DocumentStatus)
async def document_status(document_id: str):
    """Return one document's processing status."""
    try:
        record = get_document_status(document_id)
    except Exception as exc:
        logger.exception("Unable to read document processing status")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Document status is temporarily unavailable.",
        ) from exc
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document was not found.",
        )
    return record
