"""Tests for the Overpass service and Geoapify nearby-facilities API."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.rescue.main import app
from backend.rescue.models.nearby_facility import NearbyFacility
from backend.rescue.models.osm_facility import OSMFacility
from backend.rescue.services import geoapify_facility_service
from backend.rescue.services import osm_facility_service as service
from backend.rescue.utils.geo import haversine_km

client = TestClient(app)


@pytest.fixture(autouse=True)
def clear_osm_cache():
    service._CACHE.clear()
    geoapify_facility_service._CACHE.clear()
    yield
    service._CACHE.clear()
    geoapify_facility_service._CACHE.clear()


def _mock_transport(monkeypatch, handler):
    original_client = httpx.AsyncClient
    requests = []
    timeouts = []
    transport = httpx.MockTransport(
        lambda request: (requests.append(request), handler(request))[1]
    )

    def create_client(*, timeout):
        timeouts.append(timeout)
        return original_client(transport=transport, timeout=timeout)

    monkeypatch.setattr(service.httpx, "AsyncClient", create_client)
    return requests, timeouts


def _overpass_response():
    return {
        "elements": [
            {
                "type": "relation",
                "id": 30,
                "center": {"lat": 12.9900, "lon": 77.6100},
                "tags": {"amenity": "shelter", "name": "Community Shelter"},
            },
            {
                "type": "way",
                "id": 20,
                "center": {"lat": 12.9800, "lon": 77.6000},
                "tags": {
                    "healthcare": "clinic",
                    "name": "Neighborhood Clinic",
                    "addr:street": "Market Road",
                    "addr:city": "Bengaluru",
                },
            },
            {
                "type": "node",
                "id": 10,
                "lat": 12.9716,
                "lon": 77.5946,
                "tags": {
                    "amenity": "hospital",
                    "name": "Central Hospital",
                    "addr:postcode": "560001",
                },
            },
            {
                "type": "node",
                "id": 10,
                "lat": 12.9716,
                "lon": 77.5946,
                "tags": {"amenity": "hospital", "name": "Duplicate"},
            },
            {
                "type": "way",
                "id": 40,
                "center": {"lat": 12.9750, "lon": 77.5990},
                "tags": {"amenity": "doctors"},
            },
        ]
    }


def test_search_parses_node_way_relation_sorts_and_deduplicates(monkeypatch):
    requests, timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_overpass_response())
    )

    facilities = asyncio.run(
        service.search_nearby_facilities(12.9716, 77.5946, radius_km=10.0)
    )

    assert [(item.osm_type, item.osm_id) for item in facilities] == [
        ("node", 10),
        ("way", 20),
        ("relation", 30),
    ]
    assert [item.facility_type for item in facilities] == [
        "hospital",
        "clinic",
        "shelter",
    ]
    assert facilities[0].source == "OPENSTREETMAP"
    assert facilities[0].distance_km == 0
    assert facilities[1].distance_km == round(
        haversine_km(12.9716, 77.5946, 12.9800, 77.6000), 3
    )
    assert facilities[1].address == {"street": "Market Road", "city": "Bengaluru"}
    assert facilities[0].address == {"postcode": "560001"}
    assert requests[0].method == "POST"
    assert requests[0].url == "https://overpass-api.de/api/interpreter"
    query = parse_qs(requests[0].content.decode())["data"][0]
    assert "around:10000,12.9716000,77.5946000" in query
    assert timeouts[0].connect == 3
    assert timeouts[0].read == 15


def test_search_keeps_missing_name_and_address_unfabricated(monkeypatch):
    _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            200,
            json={
                "elements": [
                    {
                        "type": "node",
                        "id": 1,
                        "lat": 1.0,
                        "lon": 2.0,
                        "tags": {"amenity": "clinic"},
                    }
                ]
            },
        ),
    )

    facility = asyncio.run(service.search_nearby_facilities(1.0, 2.0))[0]

    assert facility.name is None
    assert facility.address == {}


def test_search_returns_empty_facilities(monkeypatch):
    _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json={"elements": []})
    )

    assert asyncio.run(service.search_nearby_facilities(1.0, 2.0)) == []


@pytest.mark.parametrize(
    ("latitude", "longitude", "radius_km"),
    [
        (90.1, 0.0, 10.0),
        (0.0, -180.1, 10.0),
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 50.1),
        (float("nan"), 0.0, 10.0),
    ],
)
def test_search_rejects_invalid_coordinates_and_radius(
    latitude, longitude, radius_km
):
    with pytest.raises(ValueError):
        asyncio.run(service.search_nearby_facilities(latitude, longitude, radius_km))


def test_search_uses_short_lived_cache(monkeypatch):
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json={"elements": []})
    )

    asyncio.run(service.search_nearby_facilities(1.0, 2.0, 4.0))
    asyncio.run(service.search_nearby_facilities(1.0, 2.0, 4.0))

    assert len(requests) == 1


def test_search_cache_is_bounded(monkeypatch):
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json={"elements": []})
    )

    async def search_unique_origins():
        for index in range(service.MAX_CACHE_ENTRIES + 1):
            await service.search_nearby_facilities(1.0, index / 100.0)

    asyncio.run(search_unique_origins())

    assert len(requests) == service.MAX_CACHE_ENTRIES + 1
    assert len(service._CACHE) == service.MAX_CACHE_ENTRIES


def test_search_uses_configured_overpass_endpoint(monkeypatch):
    monkeypatch.setenv(
        service.OVERPASS_URL_ENV, "https://overpass.example/api/interpreter"
    )
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json={"elements": []})
    )

    asyncio.run(service.search_nearby_facilities(1.0, 2.0))

    assert str(requests[0].url) == "https://overpass.example/api/interpreter"


def test_overpass_timeout_is_a_safe_service_error(monkeypatch):
    def timeout(request):
        raise httpx.ReadTimeout("private timeout detail", request=request)

    _mock_transport(monkeypatch, timeout)

    with pytest.raises(service.OverpassTimeoutError, match="timed out") as error:
        asyncio.run(service.search_nearby_facilities(1.0, 2.0))

    assert "private timeout detail" not in str(error.value)


@pytest.mark.parametrize(
    ("status_code", "exception_type"),
    [
        (429, service.OverpassRateLimitError),
        (503, service.OverpassUnavailableError),
    ],
)
def test_overpass_upstream_failures_are_safe_service_errors(
    monkeypatch, status_code, exception_type
):
    _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(status_code, text="private upstream detail"),
    )

    with pytest.raises(exception_type) as error:
        asyncio.run(service.search_nearby_facilities(1.0, 2.0))

    assert "private upstream detail" not in str(error.value)


def test_invalid_overpass_response_is_rejected(monkeypatch):
    _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, content=b"{invalid")
    )

    with pytest.raises(service.OverpassInvalidResponseError):
        asyncio.run(service.search_nearby_facilities(1.0, 2.0))


def test_api_delegates_to_geoapify_and_serializes_provider_neutral_facility(
    monkeypatch,
):
    call = {}

    async def return_facilities(latitude, longitude, radius_km):
        call.update(
            latitude=latitude,
            longitude=longitude,
            radius_km=radius_km,
        )
        return [
            NearbyFacility(
                facility_id="geo-place-9",
                source="GEOAPIFY",
                name=None,
                facility_type="shelter",
                latitude=latitude,
                longitude=longitude,
                distance_km=0.0,
                address=None,
            )
        ]

    def reject_overpass(*_args, **_kwargs):
        raise AssertionError("The nearby-facilities endpoint used Overpass.")

    monkeypatch.setattr(
        geoapify_facility_service, "search_nearby_facilities", return_facilities
    )
    monkeypatch.setattr(service, "search_nearby_facilities", reject_overpass)
    response = client.get(
        "/nearby-facilities",
        params={"latitude": 12.0, "longitude": 77.0, "radius_km": 5.0},
    )

    assert response.status_code == 200
    assert call == {"latitude": 12.0, "longitude": 77.0, "radius_km": 5.0}
    assert response.json() == {
        "origin": {"latitude": 12.0, "longitude": 77.0},
        "radius_km": 5.0,
        "facilities": [
            {
                "facility_id": "geo-place-9",
                "source": "GEOAPIFY",
                "name": None,
                "original_name": None,
                "facility_type": "shelter",
                "latitude": 12.0,
                "longitude": 77.0,
                "distance_km": 0.0,
                "address": None,
                "osm_type": None,
                "osm_id": None,
            }
        ],
        "attribution": "© Geoapify | © OpenStreetMap contributors",
    }


@pytest.mark.parametrize(
    ("params", "expected_status"),
    [
        ({"latitude": 90.1, "longitude": 0}, 422),
        ({"latitude": 0, "longitude": 180.1}, 422),
        ({"latitude": 0, "longitude": 0, "radius_km": 0}, 422),
        ({"latitude": 0, "longitude": 0, "radius_km": 50.1}, 422),
        ({"longitude": 0}, 422),
    ],
)
def test_api_rejects_invalid_search_parameters(params, expected_status):
    response = client.get("/nearby-facilities", params=params)
    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("error_type", "expected_status", "expected_code"),
    [
        (geoapify_facility_service.GeoapifyTimeoutError, 504, "geoapify_timeout"),
        (
            geoapify_facility_service.GeoapifyRateLimitError,
            503,
            "geoapify_rate_limited",
        ),
        (
            geoapify_facility_service.GeoapifyConfigurationError,
            503,
            "geoapify_configuration_error",
        ),
        (
            geoapify_facility_service.GeoapifyUnavailableError,
            502,
            "geoapify_unavailable",
        ),
        (
            geoapify_facility_service.GeoapifyInvalidResponseError,
            502,
            "geoapify_invalid_response",
        ),
        (
            geoapify_facility_service.GeoapifyRequestError,
            502,
            "geoapify_request_rejected",
        ),
    ],
)
def test_api_returns_structured_upstream_errors(
    monkeypatch, error_type, expected_status, expected_code
):
    async def raise_error(*_args):
        raise error_type("safe public message")

    monkeypatch.setattr(
        geoapify_facility_service, "search_nearby_facilities", raise_error
    )
    response = client.get(
        "/nearby-facilities", params={"latitude": 1.0, "longitude": 2.0}
    )

    assert response.status_code == expected_status
    assert response.json()["detail"]["code"] == expected_code
    assert response.json()["detail"]["message"] == "safe public message"


def test_api_returns_structured_error_when_geoapify_key_is_missing(monkeypatch):
    monkeypatch.delenv(geoapify_facility_service.API_KEY_ENV, raising=False)

    response = client.get(
        "/nearby-facilities", params={"latitude": 12.0, "longitude": 77.0}
    )

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "geoapify_configuration_error",
        "message": "Geoapify facility search is not configured.",
    }


def test_existing_hospital_and_shelter_demo_endpoints_remain_separate():
    hospitals = client.get("/hospitals")
    shelters = client.get("/shelters")

    assert hospitals.status_code == shelters.status_code == 200
    assert all(item["data_source"] == "DEMO_SEED" for item in hospitals.json())
    assert all(item["data_source"] == "DEMO_SEED" for item in shelters.json())
    assert "source" not in hospitals.json()[0]
    assert "source" not in shelters.json()[0]
