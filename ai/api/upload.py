import os
import tempfile
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from ai.document_service.cleaner import TextCleaner
from ai.document_service.chunker import DocumentChunker
from ai.document_service.intelligence import DocumentIntelligenceAgent
from ai.orchestrator.orchestrator import GeoGuardianOrchestrator


router = APIRouter()
orchestrator = None
DEFAULT_MAX_UPLOAD_SIZE_BYTES = 10 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".png", ".jpg", ".jpeg"}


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


def _extract_pdf(file_path: str) -> tuple[str, int]:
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
        page_count = len(reader.pages)
        text = "\n".join(
            page_text
            for page in reader.pages
            if (page_text := page.extract_text())
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded PDF is invalid or could not be text-extracted.",
        ) from exc

    if not _has_meaningful_text(text):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The uploaded PDF contains no extractable text.",
        )
    return text, page_count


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
    district: Optional[str] = Form("Pune"),
):
    """Extract and index a supported document without fabricating its contents."""
    start_time = time.time()
    temporary_path = None
    original_filename = file.filename or ""
    extension = Path(original_filename.replace("\\", "/")).suffix.lower()
    ocr_used = False

    try:
        if extension not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Unsupported file type. Upload a PDF, TXT, PNG, JPG, or JPEG file.",
            )

        max_size = _configured_max_upload_size()
        temporary_path = await _save_upload(file, extension, max_size)

        page_count = None
        if extension == ".txt":
            text = _decode_text_file(temporary_path)
        elif extension == ".pdf":
            with open(temporary_path, "rb") as source:
                if b"%PDF-" not in source.read(1024):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="The uploaded file does not contain a valid PDF signature.",
                    )
            text, page_count = _extract_pdf(temporary_path)
        else:
            _validate_image_signature(temporary_path, extension)
            ocr_used = True
            try:
                from ai.document_service.easyocr_scanner import EasyOCRScanner

                text = EasyOCRScanner().scan_image(temporary_path)
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Text extraction from the uploaded image failed.",
                ) from exc

        if not _has_meaningful_text(text):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded file contains no meaningful extractable text.",
            )

        cleaned_text = TextCleaner.clean(text)
        if not _has_meaningful_text(cleaned_text):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded file contains no meaningful text after cleaning.",
            )

        chunks = DocumentChunker.chunk(cleaned_text)
        if not chunks:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The uploaded document did not produce any indexable text chunks.",
            )

        orch = get_orchestrator()
        intel_res = DocumentIntelligenceAgent.extract_metadata_and_entities(cleaned_text)
        meta = intel_res["metadata"]
        entities = intel_res["entities"]

        if disaster_type:
            meta["disaster_type"] = disaster_type
        if state:
            meta["state"] = state
        if district:
            meta["district"] = district
        meta["title"] = original_filename
        meta.pop("pages", None)
        if page_count is not None:
            meta["pages"] = page_count

        for hospital in entities.get("hospitals", []):
            hospital_id = f"Hospital:{hospital.replace(' ', '')}"
            orch.graph.add_node(
                hospital_id,
                "Hospital",
                {"name": hospital, "status": "Active"},
            )
            if meta.get("district"):
                orch.graph.add_edge(
                    hospital_id,
                    f"Dist:{meta['district']}",
                    "LOCATED_IN",
                )

        for road in entities.get("roads", []):
            road_id = f"Road:{road.replace(' ', '')}"
            orch.graph.add_node(road_id, "Road", {"name": road, "status": "Active"})
            if meta.get("district"):
                orch.graph.add_edge(
                    road_id,
                    f"Dist:{meta['district']}",
                    "CONNECTS",
                )

        upload_id = uuid.uuid4().hex
        for chunk in chunks:
            chunk_text = chunk["text"]
            chunk_id = f"{upload_id}_chunk_{chunk['chunk_id']}"
            chunk_meta = dict(meta)
            vector = orch.embedder.get_embedding(chunk_text)
            orch.db.upsert(chunk_id, vector, chunk_text, chunk_meta)

        elapsed_ms = (time.time() - start_time) * 1000
        return {
            "status": "success",
            "filename": original_filename,
            "chunks_indexed": len(chunks),
            "metadata_extracted": meta,
            "entities_extracted": entities,
            "ocr_processed": ocr_used,
            "latency_ms": round(elapsed_ms, 2),
        }
    except HTTPException:
        raise
    except Exception as exc:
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
