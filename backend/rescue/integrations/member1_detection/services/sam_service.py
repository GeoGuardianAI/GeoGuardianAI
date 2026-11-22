import json
import math
import os

import cv2
import httpx
import numpy as np

DEFAULT_SAM2_URL = "http://127.0.0.1:8765/segment"
SAM2_TIMEOUT = httpx.Timeout(connect=5.0, read=180.0, write=30.0, pool=5.0)


class SamServiceError(Exception):
    """Base class for expected SAM2 upstream errors."""


class SamServiceUnavailableError(SamServiceError):
    """The SAM2 service could not be reached or is unavailable."""


class SamServiceTimeoutError(SamServiceError):
    """The SAM2 service did not respond within the configured timeout."""


class SamServiceResponseError(SamServiceError):
    """The SAM2 service returned an invalid response."""


class SamService:
    """HTTP adapter for generic SAM2 image segmentation."""

    async def segment(self, image: np.ndarray) -> dict:
        if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("A three-channel image is required for segmentation.")

        try:
            encoded_successfully, encoded_image = cv2.imencode(".png", image)
        except cv2.error as exc:
            raise ValueError("Unable to encode image for segmentation.") from exc
        if not encoded_successfully:
            raise ValueError("Unable to encode image for segmentation.")

        height, width = image.shape[:2]
        url = os.getenv("GEOGUARDIAN_SAM2_URL", DEFAULT_SAM2_URL)
        try:
            async with httpx.AsyncClient(timeout=SAM2_TIMEOUT) as client:
                response = await client.post(
                    url,
                    files={
                        "file": (
                            "image.png",
                            encoded_image.tobytes(),
                            "image/png",
                        )
                    },
                )
        except httpx.TimeoutException as exc:
            raise SamServiceTimeoutError(
                "The segmentation service request timed out."
            ) from exc
        except httpx.RequestError as exc:
            raise SamServiceUnavailableError(
                "The segmentation service is unavailable."
            ) from exc

        if response.status_code == 503:
            raise SamServiceUnavailableError(
                "The segmentation service is unavailable."
            )
        if not response.is_success:
            raise SamServiceResponseError(
                "The segmentation service returned an unsuccessful response."
            )

        try:
            result = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise SamServiceResponseError(
                "The segmentation service returned invalid JSON."
            ) from exc

        self._validate_response(result, width, height)
        return result

    @staticmethod
    def _validate_response(result: object, width: int, height: int) -> None:
        expected_fields = {
            "model",
            "original_image_width",
            "original_image_height",
            "image_width",
            "image_height",
            "mask_count",
            "masks",
        }
        if not isinstance(result, dict) or not expected_fields.issubset(result):
            raise SamServiceResponseError(
                "The segmentation service returned an invalid response."
            )

        if not isinstance(result["model"], str) or not result["model"]:
            raise SamServiceResponseError(
                "The segmentation service returned an invalid response."
            )

        if (
            not SamService._is_integer(result["original_image_width"])
            or not SamService._is_integer(result["original_image_height"])
            or result["original_image_width"] != width
            or result["original_image_height"] != height
        ):
            raise SamServiceResponseError(
                "The segmentation service returned mismatched image dimensions."
            )

        processed_width = result["image_width"]
        processed_height = result["image_height"]
        if (
            not SamService._is_integer(processed_width)
            or not SamService._is_integer(processed_height)
            or processed_width <= 0
            or processed_height <= 0
        ):
            raise SamServiceResponseError(
                "The segmentation service returned invalid processed dimensions."
            )

        masks = result["masks"]
        mask_count = result["mask_count"]
        if (
            not isinstance(masks, list)
            or not SamService._is_integer(mask_count)
            or mask_count < 0
            or mask_count != len(masks)
        ):
            raise SamServiceResponseError(
                "The segmentation service returned an invalid mask list."
            )

        for mask in masks:
            SamService._validate_mask(mask, processed_width, processed_height)

    @staticmethod
    def _validate_mask(mask: object, width: int, height: int) -> None:
        expected_fields = {
            "area",
            "bbox",
            "predicted_iou",
            "stability_score",
            "segmentation",
        }
        if not isinstance(mask, dict) or not expected_fields.issubset(mask):
            raise SamServiceResponseError(
                "The segmentation service returned an invalid mask."
            )

        if not SamService._is_integer(mask["area"]) or mask["area"] < 0:
            raise SamServiceResponseError(
                "The segmentation service returned an invalid mask area."
            )

        bbox = mask["bbox"]
        if (
            not isinstance(bbox, list)
            or len(bbox) != 4
            or any(not SamService._is_finite_number(value) for value in bbox)
        ):
            raise SamServiceResponseError(
                "The segmentation service returned an invalid mask bounding box."
            )

        for score_name in ("predicted_iou", "stability_score"):
            score = mask[score_name]
            if (
                not SamService._is_finite_number(score)
                or not 0 <= score <= 1
            ):
                raise SamServiceResponseError(
                    "The segmentation service returned an invalid mask score."
                )

        segmentation = mask["segmentation"]
        if not isinstance(segmentation, dict) or not {"size", "counts"}.issubset(
            segmentation
        ):
            raise SamServiceResponseError(
                "The segmentation service returned invalid mask RLE."
            )

        size = segmentation["size"]
        if (
            not isinstance(size, list)
            or len(size) != 2
            or not all(SamService._is_integer(value) for value in size)
            or size != [height, width]
        ):
            raise SamServiceResponseError(
                "The segmentation service returned mismatched mask dimensions."
            )

        counts = segmentation["counts"]
        if not isinstance(counts, str):
            raise SamServiceResponseError(
                "The segmentation service returned invalid mask RLE."
            )
        try:
            decoded_counts = json.loads(counts)
        except json.JSONDecodeError as exc:
            raise SamServiceResponseError(
                "The segmentation service returned invalid mask RLE."
            ) from exc
        if not isinstance(decoded_counts, list) or any(
            not SamService._is_integer(value) or value < 0
            for value in decoded_counts
        ):
            raise SamServiceResponseError(
                "The segmentation service returned invalid mask RLE."
            )

    @staticmethod
    def _is_integer(value: object) -> bool:
        return isinstance(value, int) and not isinstance(value, bool)

    @staticmethod
    def _is_finite_number(value: object) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )
