"""Local Ultralytics YOLO inference for uploaded disaster imagery."""

import logging
import os
from pathlib import Path
from threading import Lock
from typing import Any

import numpy as np

from ..models.schemas import BoundingBox, DetectedObject

logger = logging.getLogger(__name__)
REPOSITORY_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_WEIGHTS_PATH = REPOSITORY_ROOT / "models" / "yolo" / "yolo11n.pt"


class YoloModelError(RuntimeError):
    """The configured local model cannot be used."""


class YoloInferenceError(RuntimeError):
    """YOLO inference failed after a model was loaded."""


class _CachedModel:
    def __init__(self, model: Any) -> None:
        self.model = model
        self.inference_lock = Lock()


_MODEL_CACHE: dict[tuple[Path, str], _CachedModel] = {}
_MODEL_CACHE_LOCK = Lock()


def _resolve_weights_path() -> Path:
    configured_path = os.getenv("GEOGUARDIAN_YOLO_WEIGHTS", "").strip()
    path = Path(configured_path) if configured_path else DEFAULT_WEIGHTS_PATH
    if not path.is_absolute():
        path = REPOSITORY_ROOT / path
    return path.resolve()


def _cuda_device_available(device_index: int = 0) -> bool:
    try:
        import torch
        return bool(
            torch.cuda.is_available()
            and device_index < torch.cuda.device_count()
        )
    except (ImportError, OSError, RuntimeError):
        return False


def _cuda_available() -> bool:
    return _cuda_device_available()


def _select_device() -> str:
    configured_device = os.getenv("GEOGUARDIAN_YOLO_DEVICE", "").strip().lower()
    if not configured_device:
        return "cuda:0" if _cuda_available() else "cpu"
    if configured_device == "cpu":
        return "cpu"
    if configured_device == "cuda":
        configured_device = "cuda:0"
    if configured_device == "cuda:0" or (
        configured_device.startswith("cuda:")
        and configured_device[5:].isdigit()
    ):
        device_index = int(configured_device.split(":", maxsplit=1)[1])
        if not _cuda_device_available(device_index):
            raise YoloModelError(
                "CUDA was explicitly requested but is unavailable."
            )
        return configured_device
    raise YoloModelError(
        "GEOGUARDIAN_YOLO_DEVICE must be 'cpu', 'cuda', or a CUDA device such as 'cuda:0'."
    )


class YoloService:
    def _load(self, weights_path: Path, device: str) -> _CachedModel:
        if not weights_path.is_file():
            raise YoloModelError(
                "YOLO weights file is unavailable. Place the model at "
                "models/yolo/yolo11n.pt or set GEOGUARDIAN_YOLO_WEIGHTS "
                "to an existing local file."
            )

        cache_key = (weights_path, device)
        with _MODEL_CACHE_LOCK:
            cached_model = _MODEL_CACHE.get(cache_key)
            if cached_model is not None:
                return cached_model

            try:
                from ultralytics import YOLO
            except Exception as exc:
                logger.exception("Ultralytics could not be imported")
                raise YoloModelError(
                    "Ultralytics is unavailable. Install the backend requirements "
                    "to enable YOLO detection."
                ) from exc

            try:
                model = YOLO(str(weights_path))
            except Exception as exc:
                logger.exception("Unable to load the configured YOLO model")
                raise YoloModelError(
                    "The configured YOLO weights could not be loaded."
                ) from exc

            cached_model = _CachedModel(model)
            _MODEL_CACHE[cache_key] = cached_model
            return cached_model

    def detect(self, image: np.ndarray) -> list[DetectedObject]:
        weights_path = _resolve_weights_path()
        device = _select_device()
        cached_model = self._load(weights_path, device)

        try:
            with cached_model.inference_lock:
                result = cached_model.model(
                    image,
                    verbose=False,
                    device=device,
                )[0]
            names = result.names
            detected_objects = []
            for box in result.boxes:
                class_id = int(box.cls[0])
                if isinstance(names, dict):
                    class_name = names.get(class_id, str(class_id))
                else:
                    class_name = names[class_id]
                coordinates = box.xyxy[0]
                detected_objects.append(
                    DetectedObject(
                        class_name=str(class_name),
                        confidence=round(float(box.conf[0]), 4),
                        bbox=BoundingBox(
                            x1=float(coordinates[0]),
                            y1=float(coordinates[1]),
                            x2=float(coordinates[2]),
                            y2=float(coordinates[3]),
                        ),
                    )
                )
            return detected_objects
        except Exception as exc:
            logger.exception("YOLO inference failed")
            raise YoloInferenceError(
                "YOLO inference failed. Verify the image and model configuration."
            ) from exc
