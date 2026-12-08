from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.rescue.integrations.member1_detection.routes import tracking
from backend.rescue.integrations.member1_detection.services import (
    bytetrack_service,
    yolo_service,
)
from backend.rescue.integrations.member1_detection.services.repository import (
    DetectionRepository,
)
from backend.rescue.integrations.member1_detection.services.yolo_service import (
    YoloInferenceError,
    YoloModelError,
)
from backend.rescue.main import app

client = TestClient(app)


def _encoded_image(extension: str) -> bytes:
    success, encoded = cv2.imencode(
        extension,
        np.zeros((16, 16, 3), dtype=np.uint8),
    )
    assert success
    return encoded.tobytes()


def _encoded_video(tmp_path, extension: str, codec: str) -> bytes:
    path = tmp_path / f"valid{extension}"
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*codec),
        5.0,
        (16, 16),
    )
    if not writer.isOpened():
        writer.release()
        pytest.skip(f"OpenCV cannot encode {extension} test videos.")
    writer.write(np.zeros((16, 16, 3), dtype=np.uint8))
    writer.release()
    return path.read_bytes()


@pytest.fixture(autouse=True)
def clear_yolo_model_cache():
    with yolo_service._MODEL_CACHE_LOCK:
        yolo_service._MODEL_CACHE.clear()
    yield
    with yolo_service._MODEL_CACHE_LOCK:
        yolo_service._MODEL_CACHE.clear()


@pytest.fixture
def api_upload_state(tmp_path, monkeypatch):
    repository = DetectionRepository(tmp_path / "detections.sqlite3")
    repository.initialize()
    (tmp_path / "uploads").mkdir()
    uploads = {}
    monkeypatch.setattr(app.state, "repository", repository, raising=False)
    monkeypatch.setattr(app.state, "uploads", uploads, raising=False)
    try:
        yield uploads
    finally:
        repository.close()


def test_upload_video_saves_and_registers_mp4(tmp_path, api_upload_state):
    video_bytes = _encoded_video(tmp_path, ".mp4", "mp4v")

    response = client.post(
        "/upload-video",
        files={"file": ("sample.mp4", video_bytes, "video/mp4")},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["asset_id"].startswith("video-")
    assert payload["filename"] == "sample.mp4"
    assert payload["content_type"] == "video/mp4"
    assert payload["bytes"] == len(video_bytes)

    saved_path = api_upload_state[payload["asset_id"]]
    file_path = Path(saved_path)
    assert file_path.is_file()
    assert file_path.read_bytes() == video_bytes
    assert file_path.stat().st_size == payload["bytes"]


@pytest.mark.parametrize(
    ("extension", "content_type", "codec"),
    [
        (".mov", "video/quicktime", "mp4v"),
        (".avi", "video/x-msvideo", "MJPG"),
    ],
)
def test_upload_video_accepts_supported_mov_and_avi(
    tmp_path, api_upload_state, extension, content_type, codec
):
    video_bytes = _encoded_video(tmp_path, extension, codec)
    response = client.post(
        "/upload-video",
        files={"file": (f"sample{extension}", video_bytes, content_type)},
    )

    assert response.status_code == 201
    saved_path = Path(api_upload_state[response.json()["asset_id"]])
    assert saved_path.read_bytes() == video_bytes


@pytest.mark.parametrize(
    ("extension", "content_type", "encoder"),
    [
        (".jpg", "image/jpeg", ".jpg"),
        (".jpeg", "image/jpeg", ".jpeg"),
        (".png", "image/png", ".png"),
        (".tif", "image/tiff", ".tiff"),
        (".tiff", "image/geotiff", ".tiff"),
    ],
)
def test_upload_image_accepts_supported_formats(
    api_upload_state, extension, content_type, encoder
):
    image_bytes = _encoded_image(encoder)
    response = client.post(
        "/upload-image",
        files={"file": (f"sample{extension}", image_bytes, content_type)},
    )

    assert response.status_code == 201
    payload = response.json()
    assert payload["filename"] == f"sample{extension}"
    assert payload["content_type"] == content_type
    assert payload["bytes"] == len(image_bytes)
    assert Path(api_upload_state[payload["asset_id"]]).read_bytes() == image_bytes


@pytest.mark.parametrize(
    ("endpoint", "filename", "content_type"),
    [
        ("/upload-image", "empty.png", "image/png"),
        ("/upload-video", "empty.mp4", "video/mp4"),
    ],
)
def test_upload_rejects_empty_files(
    tmp_path, api_upload_state, endpoint, filename, content_type
):
    response = client.post(
        endpoint,
        files={"file": (filename, b"", content_type)},
    )

    assert response.status_code == 400
    assert not api_upload_state
    assert list((tmp_path / "uploads").iterdir()) == []


def test_upload_rejects_unsupported_extension(api_upload_state):
    response = client.post(
        "/upload-image",
        files={"file": ("sample.bmp", b"not an image", "image/bmp")},
    )

    assert response.status_code == 415


@pytest.mark.parametrize(
    ("filename", "body", "content_type"),
    [
        ("sample.png", b"not an image", "image/jpeg"),
        ("sample.jpg", None, "image/jpeg"),
    ],
)
def test_upload_rejects_mime_or_signature_mismatch(
    api_upload_state, filename, body, content_type
):
    if body is None:
        body = _encoded_image(".png")
    response = client.post(
        "/upload-image",
        files={"file": (filename, body, content_type)},
    )

    assert response.status_code == 415
    assert not api_upload_state


@pytest.mark.parametrize(
    ("endpoint", "filename", "content_type"),
    [
        ("/upload-image", "broken.jpg", "image/jpeg"),
        ("/upload-video", "broken.mp4", "video/mp4"),
    ],
)
def test_upload_rejects_malformed_media_and_cleans_partial_file(
    tmp_path, api_upload_state, endpoint, filename, content_type
):
    response = client.post(
        endpoint,
        files={"file": (filename, b"not media content", content_type)},
    )

    assert response.status_code == 400
    assert not api_upload_state
    assert list((tmp_path / "uploads").iterdir()) == []


@pytest.mark.parametrize(
    ("endpoint", "filename", "content_type", "limit_name", "body"),
    [
        (
            "/upload-image",
            "large.png",
            "image/png",
            "GEOGUARDIAN_IMAGE_UPLOAD_MAX_BYTES",
            b"x" * 32,
        ),
        (
            "/upload-video",
            "large.mp4",
            "video/mp4",
            "GEOGUARDIAN_VIDEO_UPLOAD_MAX_BYTES",
            b"x" * 32,
        ),
    ],
)
def test_upload_enforces_configured_per_file_limits(
    tmp_path,
    api_upload_state,
    monkeypatch,
    endpoint,
    filename,
    content_type,
    limit_name,
    body,
):
    monkeypatch.setenv(limit_name, "16")
    response = client.post(
        endpoint,
        files={"file": (filename, body, content_type)},
    )

    assert response.status_code == 413
    assert not api_upload_state
    assert list((tmp_path / "uploads").iterdir()) == []


def test_upload_enforces_aggregate_storage_limit(
    tmp_path, api_upload_state, monkeypatch
):
    image_bytes = _encoded_image(".png")
    monkeypatch.setenv(
        "GEOGUARDIAN_DETECTION_UPLOAD_STORAGE_MAX_BYTES",
        str(len(image_bytes)),
    )

    first_response = client.post(
        "/upload-image",
        files={"file": ("first.png", image_bytes, "image/png")},
    )
    second_response = client.post(
        "/upload-image",
        files={"file": ("second.png", image_bytes, "image/png")},
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 413
    assert len(api_upload_state) == 1
    assert len(list((tmp_path / "uploads").iterdir())) == 1


def test_upload_uses_safe_server_filename_for_traversal_name(api_upload_state):
    image_bytes = _encoded_image(".png")
    response = client.post(
        "/upload-image",
        files={"file": ("../../../../victim.png", image_bytes, "image/png")},
    )

    assert response.status_code == 201
    payload = response.json()
    saved_path = Path(api_upload_state[payload["asset_id"]])
    assert payload["filename"] == "victim.png"
    assert saved_path.name == f"{payload['asset_id']}.png"
    assert saved_path.parent.name == "uploads"


def test_uploaded_video_remains_usable_by_tracking_route(
    tmp_path, api_upload_state, monkeypatch
):
    video_bytes = _encoded_video(tmp_path, ".mp4", "mp4v")
    upload_response = client.post(
        "/upload-video",
        files={"file": ("tracking.mp4", video_bytes, "video/mp4")},
    )
    assert upload_response.status_code == 201

    calls = []

    def mock_track(self, path, max_frames=300):
        calls.append((path, max_frames))
        return {"frames_processed": 1, "detections": []}

    monkeypatch.setattr(tracking.ByteTrackService, "track", mock_track)
    response = client.post(
        "/track",
        json={"asset_id": upload_response.json()["asset_id"], "max_frames": 5},
    )

    assert response.status_code == 200
    assert calls == [
        (Path(api_upload_state[upload_response.json()["asset_id"]]), 5)
    ]


def test_upload_video_rejects_unsupported_content_type(api_upload_state):
    response = client.post(
        "/upload-video",
        files={"file": ("sample.png", b"not a video", "image/png")},
    )

    assert response.status_code == 415


@pytest.mark.parametrize(
    ("asset_id", "registered_path"),
    [
        ("missing-video", None),
        ("invalid-video", "does-not-exist.mp4"),
    ],
)
def test_track_returns_404_for_missing_or_invalid_uploaded_asset(
    tmp_path, api_upload_state, asset_id, registered_path
):
    if registered_path is not None:
        api_upload_state[asset_id] = str(tmp_path / registered_path)

    response = client.post("/track", json={"asset_id": asset_id})

    assert response.status_code == 404


def test_track_passes_resolved_path_and_frame_limit_and_returns_result(
    tmp_path, api_upload_state, monkeypatch
):
    video_path = tmp_path / "uploaded.mp4"
    video_path.write_bytes(b"mock video")
    api_upload_state["track-success"] = str(video_path)
    service_response = {
        "frames_processed": 1,
        "frames_with_detections": 1,
        "unique_tracks": 1,
        "detections": [
            {
                "frame_index": 0,
                "class": "person",
                "confidence": 0.9,
                "bbox": {"x1": 1.0, "y1": 2.0, "x2": 10.0, "y2": 20.0},
                "track_id": 7,
            }
        ],
    }
    calls = []

    def mock_track(self, path, max_frames=300):
        calls.append((path, max_frames))
        return service_response

    monkeypatch.setattr(tracking.ByteTrackService, "track", mock_track)

    response = client.post(
        "/track",
        json={"asset_id": "track-success", "max_frames": 17},
    )

    assert response.status_code == 200
    assert response.json() == service_response
    assert calls == [(video_path, 17)]


@pytest.mark.parametrize(
    ("error", "status_code", "detail"),
    [
        (
            YoloModelError("private model path"),
            503,
            "Video tracking model is unavailable or not configured.",
        ),
        (
            YoloInferenceError("private inference details"),
            500,
            "Video tracking could not be completed.",
        ),
        (
            ValueError("private invalid-input details"),
            422,
            "Invalid video or tracking input.",
        ),
        (
            RuntimeError("private unexpected details"),
            500,
            "Video tracking could not be completed.",
        ),
    ],
)
def test_track_maps_service_errors_to_safe_http_responses(
    tmp_path,
    api_upload_state,
    monkeypatch,
    error,
    status_code,
    detail,
):
    video_path = tmp_path / "error-case.mp4"
    video_path.write_bytes(b"mock video")
    api_upload_state["track-error"] = str(video_path)

    def raise_error(self, path, max_frames=300):
        raise error

    monkeypatch.setattr(tracking.ByteTrackService, "track", raise_error)

    response = client.post("/track", json={"asset_id": "track-error"})

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
    assert str(error) not in response.text


def test_tracking_service_limits_frames_preserves_detections_and_closes_stream(
    tmp_path, monkeypatch
):
    video_path = tmp_path / "tracking.mp4"
    video_path.write_bytes(b"mock video")
    weights_path = tmp_path / "weights.pt"
    weights_path.touch()
    monkeypatch.setattr(
        bytetrack_service, "_resolve_weights_path", lambda: weights_path
    )
    monkeypatch.setattr(bytetrack_service, "_select_device", lambda: "cpu")

    detected_box = SimpleNamespace(
        cls=[2],
        conf=[0.876543],
        xyxy=[[10, 20, 30, 40]],
        id=[41],
    )
    results = [
        SimpleNamespace(boxes=[detected_box], names={2: "person"}),
        SimpleNamespace(boxes=[], names={}),
        SimpleNamespace(boxes=[detected_box], names={2: "person"}),
    ]

    class ResultStream:
        def __init__(self, items):
            self._items = iter(items)
            self.items_yielded = 0
            self.close = Mock()

        def __iter__(self):
            return self

        def __next__(self):
            item = next(self._items)
            self.items_yielded += 1
            return item

    result_stream = ResultStream(results)
    model = SimpleNamespace(track=Mock(return_value=result_stream))
    cached_model = SimpleNamespace(model=model, inference_lock=Lock())
    with yolo_service._MODEL_CACHE_LOCK:
        yolo_service._MODEL_CACHE[(weights_path, "cpu")] = cached_model

    response = bytetrack_service.ByteTrackService().track(
        video_path, max_frames=2
    )

    model.track.assert_called_once_with(
        source=str(video_path),
        tracker="bytetrack.yaml",
        stream=True,
        persist=False,
        device="cpu",
        verbose=False,
    )
    assert result_stream.items_yielded == 2
    result_stream.close.assert_called_once_with()
    assert response == {
        "frames_processed": 2,
        "frames_with_detections": 1,
        "unique_tracks": 1,
        "detections": [
            {
                "class": "person",
                "confidence": 0.8765,
                "bbox": {"x1": 10.0, "y1": 20.0, "x2": 30.0, "y2": 40.0},
                "track_id": 41,
                "frame_index": 0,
            }
        ],
    }


def test_tracking_service_rejects_missing_video_file(tmp_path, monkeypatch):
    select_device = Mock(return_value="cpu")
    monkeypatch.setattr(bytetrack_service, "_select_device", select_device)

    with pytest.raises(ValueError, match="video file is unavailable"):
        bytetrack_service.ByteTrackService().track(tmp_path / "missing.mp4")

    select_device.assert_not_called()
