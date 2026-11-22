import asyncio

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.rescue.integrations.member1_detection.routes import segmentation
from backend.rescue.integrations.member1_detection.services import sam_service
from backend.rescue.integrations.member1_detection.services.sam_service import (
    SamService,
    SamServiceResponseError,
    SamServiceTimeoutError,
    SamServiceUnavailableError,
)
from backend.rescue.main import app

client = TestClient(app)
IMAGE = np.zeros((2, 3, 3), dtype=np.uint8)


def _segmentation_response() -> dict:
    return {
        "model": "sam2.1_hiera_tiny",
        "original_image_width": 3,
        "original_image_height": 2,
        "image_width": 3,
        "image_height": 2,
        "mask_count": 1,
        "masks": [
            {
                "area": 2,
                "bbox": [0, 0, 2, 1],
                "predicted_iou": 0.91,
                "stability_score": 0.95,
                "segmentation": {"size": [2, 3], "counts": "[1,2,3]"},
            }
        ],
    }


def _mock_transport(monkeypatch, handler):
    async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    timeouts = []

    def create_client(*, timeout):
        timeouts.append(timeout)
        return async_client(transport=transport, timeout=timeout)

    monkeypatch.setattr(sam_service.httpx, "AsyncClient", create_client)
    return timeouts


def test_sam_service_posts_png_and_validates_success(monkeypatch):
    response_body = _segmentation_response()
    requests = []

    def handle_request(request):
        requests.append(request)
        return httpx.Response(200, json=response_body)

    timeouts = _mock_transport(monkeypatch, handle_request)
    monkeypatch.setenv("GEOGUARDIAN_SAM2_URL", "http://sam.test/segment")

    result = asyncio.run(SamService().segment(IMAGE))

    assert result == response_body
    assert len(requests) == 1
    assert str(requests[0].url) == "http://sam.test/segment"
    assert "name=\"file\"" in requests[0].content.decode("latin1")
    assert "filename=\"image.png\"" in requests[0].content.decode("latin1")
    assert "Content-Type: image/png" in requests[0].content.decode("latin1")
    assert timeouts[0].connect == 5
    assert timeouts[0].read == 180
    assert timeouts[0].write == 30
    assert timeouts[0].pool == 5


def test_sam_service_connection_failure_is_unavailable(monkeypatch):
    def handle_request(request):
        raise httpx.ConnectError("private connection detail", request=request)

    _mock_transport(monkeypatch, handle_request)

    with pytest.raises(SamServiceUnavailableError, match="unavailable"):
        asyncio.run(SamService().segment(IMAGE))


def test_sam_service_upstream_503_is_unavailable(monkeypatch):
    _mock_transport(
        monkeypatch,
        lambda request: httpx.Response(503, text="private upstream detail"),
    )

    with pytest.raises(SamServiceUnavailableError, match="unavailable"):
        asyncio.run(SamService().segment(IMAGE))


def test_sam_service_read_timeout_is_timeout_error(monkeypatch):
    def handle_request(request):
        raise httpx.ReadTimeout("private timeout detail", request=request)

    _mock_transport(monkeypatch, handle_request)

    with pytest.raises(SamServiceTimeoutError, match="timed out"):
        asyncio.run(SamService().segment(IMAGE))


def test_sam_service_rejects_malformed_json(monkeypatch):
    _mock_transport(
        monkeypatch,
        lambda request: httpx.Response(200, content=b"{invalid json"),
    )

    with pytest.raises(SamServiceResponseError, match="invalid JSON"):
        asyncio.run(SamService().segment(IMAGE))


def test_sam_service_rejects_invalid_mask_rle(monkeypatch):
    response_body = _segmentation_response()
    response_body["masks"][0]["segmentation"]["counts"] = "[1,-2,3]"
    _mock_transport(monkeypatch, lambda request: httpx.Response(200, json=response_body))

    with pytest.raises(SamServiceResponseError, match="invalid mask RLE"):
        asyncio.run(SamService().segment(IMAGE))


def test_sam_service_image_encoding_failure_is_value_error(monkeypatch):
    monkeypatch.setattr(sam_service.cv2, "imencode", lambda *_args: (False, None))

    with pytest.raises(ValueError, match="Unable to encode image"):
        asyncio.run(SamService().segment(IMAGE))


@pytest.mark.parametrize(
    ("service_error", "status_code", "detail"),
    [
        (
            SamServiceUnavailableError,
            503,
            "Segmentation service is unavailable.",
        ),
        (
            SamServiceTimeoutError,
            504,
            "Segmentation service timed out.",
        ),
        (
            SamServiceResponseError,
            502,
            "Segmentation service returned an invalid response.",
        ),
    ],
)
def test_segmentation_route_maps_sam_service_errors(
    tmp_path, monkeypatch, service_error, status_code, detail
):
    monkeypatch.setattr(segmentation, "upload_path", lambda _request, _asset_id: tmp_path)
    monkeypatch.setattr(
        segmentation.RasterService,
        "read",
        lambda _self, _path: IMAGE,
    )

    async def raise_service_error(_self, _image):
        raise service_error("private implementation details")

    monkeypatch.setattr(segmentation.SamService, "segment", raise_service_error)

    response = client.post("/segment", json={"asset_id": "sam-route-test"})

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
