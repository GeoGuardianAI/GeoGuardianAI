import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2
from fastapi import APIRouter, File, HTTPException, Request, UploadFile

router = APIRouter(tags=["uploads"])

IMAGE_MIME_TYPES = {
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
    ".png": {"image/png"},
    ".tif": {"image/tiff", "image/geotiff"},
    ".tiff": {"image/tiff", "image/geotiff"},
}
VIDEO_MIME_TYPES = {
    ".mp4": {"video/mp4"},
    ".mov": {"video/quicktime"},
    ".avi": {"video/x-msvideo"},
}
IMAGE_FORMATS = {
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".tif": "tiff",
    ".tiff": "tiff",
}
VIDEO_FORMATS = {".mp4": "mp4", ".mov": "mov", ".avi": "avi"}
IMAGE_UPLOAD_MAX_BYTES = 50 * 1024 * 1024
VIDEO_UPLOAD_MAX_BYTES = 1024 * 1024 * 1024
DETECTION_UPLOAD_STORAGE_MAX_BYTES = 2 * 1024 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 1024 * 1024
ISO_BMFF_HEADER_MAX_BYTES = 64 * 1024


class _UploadQuota:
    def __init__(self, stored_bytes: int) -> None:
        self.lock = Lock()
        self.stored_bytes = stored_bytes
        self.reserved_bytes = 0


def _configured_limit(name: str, default: int) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        limit = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer.") from exc
    if limit <= 0:
        raise RuntimeError(f"{name} must be a positive integer.")
    return limit


def _upload_directory(request: Request) -> Path:
    database_path = request.app.state.repository.connection.execute(
        "PRAGMA database_list"
    ).fetchone()[2]
    directory = Path(database_path).parent / "uploads"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _stored_bytes(directory: Path) -> int:
    try:
        return sum(
            path.stat().st_size
            for path in directory.iterdir()
            if path.is_file()
        )
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Upload storage could not be inspected.",
        ) from exc


def _quota_for(request: Request, directory: Path) -> _UploadQuota:
    quotas = getattr(request.app.state, "detection_upload_quotas", None)
    if quotas is None:
        quotas = {}
        request.app.state.detection_upload_quotas = quotas

    key = str(directory.resolve())
    quota = quotas.get(key)
    if quota is None:
        quota = _UploadQuota(_stored_bytes(directory))
        quotas[key] = quota
    return quota


def _client_filename(file: UploadFile) -> tuple[str, str]:
    supplied_name = file.filename or ""
    basename = supplied_name.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    extension = Path(basename).suffix.lower()
    if not basename or not extension:
        raise HTTPException(
            status_code=415,
            detail="The uploaded filename must have a supported file extension.",
        )
    return basename, extension


def _detect_format(path: Path) -> str | None:
    file_size = path.stat().st_size
    with path.open("rb") as source:
        header = source.read(ISO_BMFF_HEADER_MAX_BYTES)

    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header[:4] in {
        b"II*\x00",
        b"MM\x00*",
        b"II+\x00",
        b"MM\x00+",
    }:
        return "tiff"
    if header[:4] == b"RIFF" and header[8:12] in {b"AVI ", b"AVIX"}:
        return "avi"

    if len(header) < 16 or header[4:8] != b"ftyp":
        return None

    box_size = int.from_bytes(header[:4], "big")
    header_size = 8
    if box_size == 1:
        if len(header) < 24:
            return None
        box_size = int.from_bytes(header[8:16], "big")
        header_size = 16

    minimum_box_size = header_size + 8
    if (
        box_size < minimum_box_size
        or box_size > file_size
        or (box_size - minimum_box_size) % 4 != 0
    ):
        return None

    major_brand = header[header_size : header_size + 4]
    return "mov" if major_brand == b"qt  " else "mp4"


def _validate_decodable_image(path: Path) -> None:
    try:
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    except cv2.error as exc:
        raise HTTPException(
            status_code=400,
            detail="The uploaded image is malformed or cannot be decoded.",
        ) from exc
    if image is None or image.size == 0:
        raise HTTPException(
            status_code=400,
            detail="The uploaded image is malformed or cannot be decoded.",
        )


def _validate_decodable_video(path: Path) -> None:
    try:
        capture = cv2.VideoCapture(str(path))
        try:
            if not capture.isOpened():
                raise HTTPException(
                    status_code=400,
                    detail="The uploaded video is malformed or cannot be decoded.",
                )
            has_frame, frame = capture.read()
            if not has_frame or frame is None or frame.size == 0:
                raise HTTPException(
                    status_code=400,
                    detail="The uploaded video is malformed or cannot be decoded.",
                )
        finally:
            capture.release()
    except cv2.error as exc:
        raise HTTPException(
            status_code=400,
            detail="The uploaded video is malformed or cannot be decoded.",
        ) from exc


async def _save(request: Request, file: UploadFile, kind: str) -> dict:
    directory = None
    destination = None
    quota = None
    reserved_bytes = 0
    destination_created = False
    upload_registered = False
    try:
        filename, extension = _client_filename(file)
        if kind == "image":
            mime_types = IMAGE_MIME_TYPES
            formats = IMAGE_FORMATS
            max_upload_bytes = _configured_limit(
                "GEOGUARDIAN_IMAGE_UPLOAD_MAX_BYTES",
                IMAGE_UPLOAD_MAX_BYTES,
            )
        else:
            mime_types = VIDEO_MIME_TYPES
            formats = VIDEO_FORMATS
            max_upload_bytes = _configured_limit(
                "GEOGUARDIAN_VIDEO_UPLOAD_MAX_BYTES",
                VIDEO_UPLOAD_MAX_BYTES,
            )

        supported_mime_types = mime_types.get(extension)
        if supported_mime_types is None:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported {kind} file extension.",
            )

        content_type = (file.content_type or "").strip().lower()
        if content_type not in supported_mime_types:
            raise HTTPException(
                status_code=415,
                detail=f"The {kind} MIME type does not match its file extension.",
            )

        max_storage_bytes = _configured_limit(
            "GEOGUARDIAN_DETECTION_UPLOAD_STORAGE_MAX_BYTES",
            DETECTION_UPLOAD_STORAGE_MAX_BYTES,
        )
        directory = _upload_directory(request)
        quota = _quota_for(request, directory)
        asset_id = f"{kind}-{uuid4().hex}"
        destination = directory / f"{asset_id}{extension}"
        size = 0

        with destination.open("xb") as output:
            destination_created = True
            while chunk := await file.read(UPLOAD_CHUNK_SIZE):
                next_size = size + len(chunk)
                if next_size > max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"{kind.capitalize()} upload exceeds the configured limit of {max_upload_bytes} bytes.",
                    )

                with quota.lock:
                    if (
                        quota.stored_bytes
                        + quota.reserved_bytes
                        + len(chunk)
                        > max_storage_bytes
                    ):
                        raise HTTPException(
                            status_code=413,
                            detail="Detection upload storage has reached its configured limit.",
                        )
                    quota.reserved_bytes += len(chunk)
                    reserved_bytes += len(chunk)

                output.write(chunk)
                size = next_size

        if size == 0:
            raise HTTPException(status_code=400, detail="The uploaded file is empty.")

        detected_format = _detect_format(destination)
        if detected_format is None:
            raise HTTPException(
                status_code=400,
                detail=f"The uploaded {kind} file is malformed or has an invalid signature.",
            )
        if detected_format != formats[extension]:
            raise HTTPException(
                status_code=415,
                detail=f"The {kind} file content does not match its extension.",
            )

        if kind == "image":
            _validate_decodable_image(destination)
        else:
            _validate_decodable_video(destination)

        if not hasattr(request.app.state, "uploads"):
            request.app.state.uploads = {}
        with quota.lock:
            quota.stored_bytes += size
            quota.reserved_bytes -= reserved_bytes
            reserved_bytes = 0
            request.app.state.uploads[asset_id] = str(destination)
            upload_registered = True

        return {
            "asset_id": asset_id,
            "filename": filename,
            "content_type": content_type,
            "bytes": size,
        }
    finally:
        if quota is not None and reserved_bytes:
            with quota.lock:
                quota.reserved_bytes -= reserved_bytes
        try:
            if (
                destination_created
                and not upload_registered
                and destination is not None
            ):
                destination.unlink(missing_ok=True)
        finally:
            await file.close()


@router.post("/upload-image", status_code=201)
async def upload_image(request: Request, file: UploadFile = File(...)) -> dict:
    return await _save(request, file, "image")


@router.post("/upload-video", status_code=201)
async def upload_video(request: Request, file: UploadFile = File(...)) -> dict:
    return await _save(request, file, "video")
