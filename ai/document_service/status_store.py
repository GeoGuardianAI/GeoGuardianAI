"""Atomic JSON persistence for document processing status."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from threading import RLock
from typing import Any


_ROOT = Path(__file__).resolve().parents[2]
_LOCK = RLock()
_ALLOWED_STATUSES = {"uploaded", "processing", "indexed", "duplicate", "failed"}


def _status_path() -> Path:
    configured_path = os.getenv("GEOGUARDIAN_DOCUMENT_STATUS_PATH")
    if configured_path:
        return Path(configured_path).expanduser().resolve()
    return _ROOT / "database" / "document_status.json"


def _read_records(path: Path) -> list[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8") as source:
            records = json.load(source)
    except FileNotFoundError:
        return []
    if not isinstance(records, list) or any(
        not isinstance(record, dict) for record in records
    ):
        raise RuntimeError("Document status store has an invalid format.")
    return records


def save_document_status(record: dict[str, Any]) -> dict[str, Any]:
    """Insert or replace a validated status record, durably and atomically."""
    document_id = record.get("document_id")
    status = record.get("status")
    if not isinstance(document_id, str) or not document_id.strip():
        raise ValueError("document_id must be a non-empty string.")
    if status not in _ALLOWED_STATUSES:
        raise ValueError("Unsupported document status.")

    path = _status_path()
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        records = _read_records(path)
        replaced = False
        for index, existing in enumerate(records):
            if existing.get("document_id") == document_id:
                records[index] = dict(record)
                replaced = True
                break
        if not replaced:
            records.append(dict(record))

        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=path.parent,
                delete=False,
            ) as destination:
                temporary_path = Path(destination.name)
                json.dump(
                    records,
                    destination,
                    ensure_ascii=False,
                    allow_nan=False,
                    indent=2,
                )
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary_path, path)
        finally:
            if temporary_path is not None and temporary_path.exists():
                temporary_path.unlink()
    return dict(record)


def list_document_statuses() -> list[dict[str, Any]]:
    """Return persisted statuses, newest first."""
    path = _status_path()
    with _LOCK:
        records = _read_records(path)
    return list(reversed(records))


def get_document_status(document_id: str) -> dict[str, Any] | None:
    """Return one persisted document status, if present."""
    return next(
        (
            record
            for record in list_document_statuses()
            if record.get("document_id") == document_id
        ),
        None,
    )