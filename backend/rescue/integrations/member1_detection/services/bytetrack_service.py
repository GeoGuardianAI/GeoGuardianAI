"""Ultralytics ByteTrack inference for local video files."""

import logging
from itertools import islice
from pathlib import Path
from typing import Any

from ..models.schemas import BoundingBox, DetectedObject
from .yolo_service import (
    YoloInferenceError,
    YoloService,
    _resolve_weights_path,
    _select_device,
)

logger = logging.getLogger(__name__)


class ByteTrackService:
    """Run bounded ByteTrack inference using the shared cached YOLO model."""

    def track(self, video_path: str | Path, max_frames: int = 300) -> dict[str, Any]:
        if (
            not isinstance(max_frames, int)
            or isinstance(max_frames, bool)
            or max_frames < 1
        ):
            raise ValueError("max_frames must be a positive integer.")

        path = Path(video_path)
        if not path.is_file():
            raise ValueError("The supplied video file is unavailable.")

        device = _select_device()
        cached_model = YoloService()._load(_resolve_weights_path(), device)
        frames_processed = 0
        frames_with_detections = 0
        unique_tracks: set[int] = set()
        detections: list[dict[str, Any]] = []
        result_stream = None

        try:
            with cached_model.inference_lock:
                result_stream = cached_model.model.track(
                    source=str(path),
                    tracker="bytetrack.yaml",
                    stream=True,
                    persist=False,
                    device=device,
                    verbose=False,
                )
                try:
                    for frame_index, result in enumerate(
                        islice(result_stream, max_frames)
                    ):
                        frames_processed += 1
                        boxes = result.boxes
                        if boxes is None:
                            continue

                        frame_detections = []
                        names = result.names
                        for box in boxes:
                            class_id = int(box.cls[0])
                            class_name = (
                                names.get(class_id, str(class_id))
                                if isinstance(names, dict)
                                else names[class_id]
                            )
                            coordinates = box.xyxy[0]
                            track_id = int(box.id[0]) if box.id is not None else None
                            detected_object = DetectedObject(
                                class_name=str(class_name),
                                confidence=round(float(box.conf[0]), 4),
                                bbox=BoundingBox(
                                    x1=float(coordinates[0]),
                                    y1=float(coordinates[1]),
                                    x2=float(coordinates[2]),
                                    y2=float(coordinates[3]),
                                ),
                                track_id=track_id,
                            )
                            detection = detected_object.model_dump(
                                mode="json", by_alias=True
                            )
                            detection["frame_index"] = frame_index
                            frame_detections.append(detection)
                            if track_id is not None:
                                unique_tracks.add(track_id)

                        if frame_detections:
                            frames_with_detections += 1
                            detections.extend(frame_detections)
                finally:
                    close = getattr(result_stream, "close", None)
                    if callable(close):
                        close()
        except Exception as exc:
            logger.exception("YOLO video tracking failed")
            raise YoloInferenceError(
                "YOLO video tracking failed. Verify the video and model configuration."
            ) from exc

        return {
            "frames_processed": frames_processed,
            "frames_with_detections": frames_with_detections,
            "unique_tracks": len(unique_tracks),
            "detections": detections,
        }
