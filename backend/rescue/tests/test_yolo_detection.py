import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.rescue.integrations.member1_detection.models.schemas import (
    BoundingBox,
    Coordinates,
    DetectedObject,
    Incident,
)
from backend.rescue.integrations.member1_detection.routes import detection
from backend.rescue.integrations.member1_detection.services.repository import (
    DetectionRepository,
)
from backend.rescue.integrations.member1_detection.services import yolo_service
from backend.rescue.integrations.member1_detection.services.damage_service import (
    DamageAssessmentService,
)
from backend.rescue.integrations.member1_detection.services.yolo_service import (
    YoloModelError,
)
from backend.rescue.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "label_field",
    ["class", "class_name"],
)
def test_detected_object_accepts_api_alias_and_field_name(label_field):
    detected_object = DetectedObject.model_validate(
        {
            label_field: "truck",
            "confidence": 0.81,
            "bbox": {"x1": 1, "y1": 2, "x2": 10, "y2": 20},
        }
    )

    assert detected_object.class_name == "truck"


def test_detected_object_serializes_with_api_alias():
    detected_object = DetectedObject(
        class_name="boat",
        confidence=0.66,
        bbox={"x1": 1, "y1": 2, "x2": 10, "y2": 20},
    )

    assert detected_object.model_dump(by_alias=True) == {
        "class": "boat",
        "confidence": 0.66,
        "bbox": {"x1": 1.0, "y1": 2.0, "x2": 10.0, "y2": 20.0},
        "track_id": None,
    }


def _incident_with_detected_object() -> Incident:
    return Incident(
        incident_id="INC-REPOSITORY-TEST",
        disaster="Unclassified objects detected",
        location="Test location",
        confidence=0.72,
        affected_area_sqkm=0,
        damaged_buildings=0,
        detected_objects=[
            DetectedObject(
                class_name="person",
                confidence=0.72,
                bbox=BoundingBox(x1=1, y1=2, x2=10, y2=20),
            )
        ],
        coordinates=Coordinates(lat=12.5, lng=77.5),
        timestamp=datetime(2026, 11, 6, tzinfo=timezone.utc),
    )


def test_detection_repository_lists_saved_incident_and_object(tmp_path):
    repository = DetectionRepository(tmp_path / "detections.sqlite3")
    repository.initialize()
    incident = _incident_with_detected_object()
    try:
        repository.save(incident)

        retrieved = repository.list()

        assert len(retrieved) == 1
        assert retrieved[0].incident_id == incident.incident_id
        assert retrieved[0].detected_objects[0].class_name == "person"
        assert retrieved[0].detected_objects[0].confidence == 0.72
    finally:
        repository.close()


@pytest.fixture(autouse=True)
def clear_yolo_model_cache():
    with yolo_service._MODEL_CACHE_LOCK:
        yolo_service._MODEL_CACHE.clear()
    yield
    with yolo_service._MODEL_CACHE_LOCK:
        yolo_service._MODEL_CACHE.clear()


def _detected_object(class_name: str, confidence: float = 0.8) -> DetectedObject:
    return DetectedObject(
        class_name=class_name,
        confidence=confidence,
        bbox={"x1": 1, "y1": 2, "x2": 10, "y2": 20},
    )


def test_default_weights_resolve_to_repository_local_model(monkeypatch):
    monkeypatch.delenv("GEOGUARDIAN_YOLO_WEIGHTS", raising=False)

    expected = (
        yolo_service.REPOSITORY_ROOT / "models" / "yolo" / "yolo11n.pt"
    ).resolve()
    assert yolo_service._resolve_weights_path() == expected


def test_relative_weights_override_resolves_against_repository_root(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(yolo_service, "REPOSITORY_ROOT", tmp_path)
    monkeypatch.setenv("GEOGUARDIAN_YOLO_WEIGHTS", r"models\custom.pt")

    assert yolo_service._resolve_weights_path() == (
        tmp_path / "models" / "custom.pt"
    ).resolve()


def test_missing_weights_fail_without_loading_ultralytics(tmp_path, monkeypatch):
    monkeypatch.setattr(yolo_service, "REPOSITORY_ROOT", tmp_path)
    monkeypatch.setenv("GEOGUARDIAN_YOLO_WEIGHTS", "missing.pt")
    monkeypatch.setenv("GEOGUARDIAN_YOLO_DEVICE", "cpu")
    import_ultralytics = Mock()
    monkeypatch.setitem(
        sys.modules,
        "ultralytics",
        SimpleNamespace(YOLO=import_ultralytics),
    )

    with pytest.raises(YoloModelError, match="weights file is unavailable"):
        yolo_service.YoloService().detect(np.zeros((2, 2, 3), dtype=np.uint8))

    import_ultralytics.assert_not_called()


@pytest.mark.parametrize(
    ("cuda_available", "expected"),
    [(False, "cpu"), (True, "cuda:0")],
)
def test_default_device_selection(cuda_available, expected, monkeypatch):
    monkeypatch.delenv("GEOGUARDIAN_YOLO_DEVICE", raising=False)
    monkeypatch.setattr(yolo_service, "_cuda_available", lambda: cuda_available)

    assert yolo_service._select_device() == expected


def test_explicit_cuda_device_fails_when_cuda_is_unavailable(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_YOLO_DEVICE", "cuda:0")
    monkeypatch.setattr(
        yolo_service,
        "_cuda_device_available",
        lambda device_index: False,
    )

    with pytest.raises(YoloModelError, match="CUDA was explicitly requested"):
        yolo_service._select_device()


def test_explicit_cuda_device_fails_when_index_is_unavailable(monkeypatch):
    monkeypatch.setenv("GEOGUARDIAN_YOLO_DEVICE", "cuda:1")
    checked_devices = []

    def cuda_device_available(device_index):
        checked_devices.append(device_index)
        return False

    monkeypatch.setattr(
        yolo_service,
        "_cuda_device_available",
        cuda_device_available,
    )

    with pytest.raises(YoloModelError, match="CUDA was explicitly requested"):
        yolo_service._select_device()
    assert checked_devices == [1]


def test_loaded_model_is_reused_and_device_is_passed_during_inference(
    tmp_path, monkeypatch
):
    weights = tmp_path / "yolo11n.pt"
    weights.touch()
    monkeypatch.setattr(yolo_service, "_resolve_weights_path", lambda: weights)
    monkeypatch.setenv("GEOGUARDIAN_YOLO_DEVICE", "cpu")

    box = SimpleNamespace(cls=[0], conf=[0.62543], xyxy=[[1, 2, 10, 20]])
    result = SimpleNamespace(names={0: "car"}, boxes=[box])
    model = Mock(return_value=[result])
    model_loader = Mock(return_value=model)
    monkeypatch.setitem(
        sys.modules,
        "ultralytics",
        SimpleNamespace(YOLO=model_loader),
    )
    service = yolo_service.YoloService()
    image = np.zeros((2, 2, 3), dtype=np.uint8)

    first = service.detect(image)
    second = yolo_service.YoloService().detect(image)

    model_loader.assert_called_once_with(str(weights))
    assert first == second
    assert first[0].class_name == "car"
    assert first[0].confidence == 0.6254
    assert first[0].bbox.x1 == 1
    assert first[0].bbox.y2 == 20
    assert model.call_count == 2
    assert all(call.kwargs["device"] == "cpu" for call in model.call_args_list)


@pytest.mark.parametrize("class_name", ["boat", "person", "car", "truck", "bus"])
def test_generic_coco_labels_are_not_classified_as_disasters(class_name):
    incident = DamageAssessmentService().assess(
        [_detected_object(class_name)],
        coords=None,
        location=None,
    )

    assert incident.disaster == "Unclassified objects detected"
    assert incident.confidence == 0
    assert incident.damaged_buildings == 0
    assert incident.affected_area_sqkm == 0


@pytest.mark.parametrize(
    ("class_name", "expected_disaster"),
    [
        ("flood", "Flood"),
        ("water", "Flood"),
        ("fire", "Fire"),
        ("smoke", "Fire"),
        ("damaged building", "Infrastructure damage"),
    ],
)
def test_disaster_specific_labels_are_classified(
    class_name, expected_disaster
):
    incident = DamageAssessmentService().assess(
        [_detected_object(class_name, confidence=0.73)],
        coords=None,
        location=None,
    )

    assert incident.disaster == expected_disaster
    assert incident.confidence == 0.73
    assert incident.affected_area_sqkm == 0
    assert incident.damaged_buildings == (
        1 if class_name == "damaged building" else 0
    )


def test_detect_route_returns_503_for_unavailable_model(tmp_path, monkeypatch):
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"mock image")
    monkeypatch.setattr(
        app.state,
        "uploads",
        {"yolo-test-asset": str(image_path)},
        raising=False,
    )
    monkeypatch.setattr(
        detection.RasterService,
        "read",
        lambda self, path: np.zeros((2, 2, 3), dtype=np.uint8),
    )
    monkeypatch.setattr(
        detection.RasterService,
        "preprocess",
        lambda self, image: image,
    )
    monkeypatch.setattr(
        detection.yolo_service,
        "detect",
        Mock(side_effect=YoloModelError("internal model path")),
    )

    response = client.post("/detect", json={"asset_id": "yolo-test-asset"})

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Object detection model is unavailable or not configured."
    }


def test_successful_detect_response_json_can_be_read_from_history(
    tmp_path, monkeypatch
):
    image_path = tmp_path / "image.png"
    image_path.write_bytes(b"mock image")
    repository = DetectionRepository(tmp_path / "incidents.sqlite3")
    repository.initialize()
    monkeypatch.setattr(app.state, "repository", repository, raising=False)
    monkeypatch.setattr(
        app.state,
        "uploads",
        {"yolo-success-asset": str(image_path)},
        raising=False,
    )
    monkeypatch.setattr(
        detection.RasterService,
        "read",
        lambda self, path: np.zeros((2, 2, 3), dtype=np.uint8),
    )
    monkeypatch.setattr(
        detection.RasterService,
        "preprocess",
        lambda self, image: image,
    )
    monkeypatch.setattr(
        detection.yolo_service,
        "detect",
        lambda image: [
            DetectedObject(
                class_name="boat",
                confidence=0.66,
                bbox={"x1": 1, "y1": 2, "x2": 10, "y2": 20},
            )
        ],
    )
    try:
        response = client.post(
            "/detect",
            json={
                "asset_id": "yolo-success-asset",
                "coordinates": {"lat": 12.5, "lng": 77.5},
            },
        )

        assert response.status_code == 200
        response_object = response.json()["detected_objects"][0]
        assert response_object["class"] == "boat"
        assert "class_name" not in response_object
        assert response_object["confidence"] == 0.66

        history_response = client.get("/detections?limit=100")

        assert history_response.status_code == 200
        history_object = history_response.json()[0]["detected_objects"][0]
        assert history_object["class"] == "boat"
        assert history_object["confidence"] == 0.66
    finally:
        repository.close()


def test_detect_route_keeps_request_validation_as_422():
    response = client.post(
        "/detect",
        json={
            "asset_id": "unused",
            "coordinates": {"lat": 91, "lng": 0},
        },
    )

    assert response.status_code == 422
