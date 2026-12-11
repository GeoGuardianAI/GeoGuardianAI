"""Mocked tests for the independent Geoapify nearby-facilities service."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from backend.rescue.services import geoapify_facility_service as service
from backend.rescue.utils.geo import haversine_km

ORIGIN = (12.9716, 77.5946)


@pytest.fixture(autouse=True)
def clear_geoapify_cache():
    service._CACHE.clear()
    service._DETAILS_CACHE.clear()
    yield
    service._CACHE.clear()
    service._DETAILS_CACHE.clear()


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


def _feature(
    place_id,
    category,
    latitude,
    longitude,
    *,
    name=None,
    datasource=None,
    **properties,
):
    feature_properties = {
        "place_id": place_id,
        "categories": [category],
        **properties,
    }
    if name is not None:
        feature_properties["name"] = name
        if datasource is None:
            datasource = {"raw": {"name:en": name}}
    if datasource is not None:
        feature_properties["datasource"] = datasource
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [longitude, latitude]},
        "properties": feature_properties,
    }


def _collection(features):
    return {"type": "FeatureCollection", "features": features}


def _details(place_id, name_international):
    return _collection(
        [
            {
                "type": "Feature",
                "properties": {
                    "place_id": place_id,
                    "name_international": name_international,
                },
            }
        ]
    )


def test_search_maps_categories_coordinates_ids_distances_and_deduplicates(
    monkeypatch,
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    hospital = _feature(
        "geo-hospital-1",
        "healthcare.hospital",
        12.9716,
        77.5946,
        name="Central Hospital",
        postcode="560001",
    )
    clinic = _feature(
        "geo-clinic-2",
        "healthcare.clinic_or_praxis",
        12.9800,
        77.6000,
        name="Neighborhood Clinic",
        address_line1="Market Road",
    )
    shelter = _feature(
        "geo-shelter-3",
        "service.social_facility.shelter",
        12.9900,
        77.6100,
        name="Community Shelter",
        city="Bengaluru",
    )
    duplicate = _feature(
        "geo-hospital-1",
        "healthcare.hospital",
        12.9800,
        77.6000,
        name="Duplicate name",
    )
    unrelated = _feature("geo-other-4", "healthcare.dentist", 12.9720, 77.5950)
    outside_radius = _feature(
        "geo-outside-5", "healthcare.hospital", 13.10, 77.60
    )
    def respond(request):
        payload = json.loads(request.content)
        if payload["categories"] == [service.SHELTER_CATEGORY]:
            return httpx.Response(200, json=_collection([shelter]))
        return httpx.Response(
            200,
            json=_collection([clinic, hospital, duplicate, unrelated, outside_radius]),
        )

    requests, timeouts = _mock_transport(monkeypatch, respond)

    facilities = asyncio.run(
        service.search_nearby_facilities(*ORIGIN, radius_km=10.0)
    )

    assert [facility.facility_id for facility in facilities] == [
        "geo-hospital-1",
        "geo-clinic-2",
        "geo-shelter-3",
    ]
    assert [facility.facility_type for facility in facilities] == [
        "hospital",
        "clinic",
        "shelter",
    ]
    assert all(facility.source == "GEOAPIFY" for facility in facilities)
    assert all(
        facility.osm_type is None and facility.osm_id is None
        for facility in facilities
    )
    assert facilities[0].name == "Central Hospital"
    assert facilities[0].original_name == "Central Hospital"
    assert facilities[0].latitude == 12.9716
    assert facilities[0].longitude == 77.5946
    assert facilities[0].distance_km == 0.0
    assert facilities[0].address == {"postcode": "560001"}
    assert facilities[1].distance_km == round(
        haversine_km(*ORIGIN, 12.9800, 77.6000), 3
    )
    assert facilities[1].address == {"address_line1": "Market Road"}
    assert facilities[2].address == {"city": "Bengaluru"}

    request = requests[0]
    payload = json.loads(request.content)
    shelter_request = requests[1]
    shelter_payload = json.loads(shelter_request.content)
    assert request.method == "POST"
    assert shelter_request.method == "POST"
    assert str(request.url) == service.GEOAPIFY_PLACES_URL
    assert request.headers["x-api-key"] == "test-secret"
    assert shelter_request.headers["x-api-key"] == "test-secret"
    assert "test-secret" not in str(request.url)
    assert payload["categories"] == list(service.FACILITY_CATEGORIES)
    assert shelter_payload["categories"] == [service.SHELTER_CATEGORY]
    assert payload["filter"] == {
        "type": "circle",
        "lon": ORIGIN[1],
        "lat": ORIGIN[0],
        "radius": 10000.0,
    }
    assert shelter_payload["filter"] == payload["filter"]
    assert payload["bias"] == {
        "type": "proximity",
        "lon": ORIGIN[1],
        "lat": ORIGIN[0],
    }
    assert shelter_payload["bias"] == payload["bias"]
    assert payload["limit"] == 500
    assert shelter_payload["limit"] == payload["limit"]
    assert payload["lang"] == "en"
    assert shelter_payload["lang"] == payload["lang"]
    assert timeouts[0].connect == 3
    assert timeouts[0].read == 15
    assert timeouts[1].connect == 3
    assert timeouts[1].read == 15


def test_places_category_requests_run_concurrently(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    hospital = _feature(
        "geo-concurrent-hospital",
        "healthcare.hospital",
        *ORIGIN,
        name="Concurrent Hospital",
    )
    shelter = _feature(
        "geo-concurrent-shelter",
        service.SHELTER_CATEGORY,
        *ORIGIN,
        name="Concurrent Shelter",
    )
    both_started = asyncio.Event()
    started_categories = []
    active_requests = 0
    max_active_requests = 0

    async def request(_api_key, payload):
        nonlocal active_requests, max_active_requests
        categories = tuple(payload["categories"])
        started_categories.append(categories)
        active_requests += 1
        max_active_requests = max(max_active_requests, active_requests)
        if len(started_categories) == 2:
            both_started.set()
        try:
            await asyncio.wait_for(both_started.wait(), timeout=0.5)
        finally:
            active_requests -= 1
        return _collection(
            [shelter]
            if categories == (service.SHELTER_CATEGORY,)
            else [hospital]
        )

    monkeypatch.setattr(service, "_request_geoapify", request)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert set(started_categories) == {
        tuple(service.FACILITY_CATEGORIES),
        (service.SHELTER_CATEGORY,),
    }
    assert max_active_requests == 2
    assert {facility.facility_type for facility in facilities} == {
        "hospital",
        "shelter",
    }


def test_search_preserves_missing_name_and_address_and_skips_missing_ids(
    monkeypatch,
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    no_name_or_address = _feature(
        "geo-no-name",
        "healthcare.clinic_or_praxis",
        *ORIGIN,
    )
    missing_id = _feature(
        None,
        "healthcare.hospital",
        *ORIGIN,
        name="No provider ID",
    )
    _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            200, json=_collection([no_name_or_address, missing_id])
        ),
    )

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert len(facilities) == 1
    assert facilities[0].facility_id == "geo-no-name"
    assert facilities[0].name is None
    assert facilities[0].address is None


def test_search_prefers_verified_english_raw_name_without_details_request(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    feature = _feature(
        "geo-raw-english",
        "healthcare.hospital",
        *ORIGIN,
        name="الاسم الأصلي",
        datasource={"raw": {"name:en": "Verified English"}},
    )
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_collection([feature]))
    )

    facility = asyncio.run(service.search_nearby_facilities(*ORIGIN))[0]

    assert facility.name == "Verified English"
    assert facility.original_name == "الاسم الأصلي"
    assert [request.method for request in requests] == ["POST", "POST"]


def test_search_uses_verified_international_name_from_place_details(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    feature = _feature(
        "geo-details-english",
        "healthcare.clinic_or_praxis",
        *ORIGIN,
        name="الاسم الأصلي",
        datasource={"raw": {"name:en": ""}},
    )

    def respond(request):
        if request.method == "POST":
            return httpx.Response(200, json=_collection([feature]))
        assert request.url.params["id"] == "geo-details-english"
        assert request.url.params["features"] == "details,details.names"
        assert request.url.params["lang"] == "en"
        assert request.url.params["apiKey"] == "test-secret"
        return httpx.Response(
            200,
            json=_details(
                "geo-details-english",
                {"en": "Verified English", "ar": "اسم"},
            ),
        )

    requests, _timeouts = _mock_transport(monkeypatch, respond)

    facility = asyncio.run(service.search_nearby_facilities(*ORIGIN))[0]

    assert facility.name == "Verified English"
    assert facility.original_name == "الاسم الأصلي"
    assert [request.method for request in requests] == ["POST", "POST", "GET"]


@pytest.mark.parametrize(
    "international_names",
    [None, {}, {"en": None}, {"en": ""}, {"en": "   "}],
)
@pytest.mark.parametrize("raw_english_name", [None, "", "  "])
def test_search_preserves_provider_name_when_no_verified_english_name(
    monkeypatch, international_names, raw_english_name
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    feature = _feature(
        "geo-no-english",
        "healthcare.hospital",
        *ORIGIN,
        name="اسم المنشأة",
        datasource={"raw": {"name:en": raw_english_name}},
    )

    def respond(request):
        if request.method == "POST":
            return httpx.Response(200, json=_collection([feature]))
        return httpx.Response(
            200, json=_details("geo-no-english", international_names)
        )

    requests, _timeouts = _mock_transport(monkeypatch, respond)

    facility = asyncio.run(service.search_nearby_facilities(*ORIGIN))[0]

    assert facility.name == "اسم المنشأة"
    assert facility.original_name == "اسم المنشأة"
    assert [request.method for request in requests] == ["POST", "POST", "GET"]


def test_search_deduplicates_facilities_returned_by_both_category_queries(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    combined_facility = _feature(
        "geo-shared-place",
        "healthcare.hospital",
        *ORIGIN,
        name="Mapped Hospital",
    )
    duplicate_shelter = _feature(
        "geo-shared-place",
        service.SHELTER_CATEGORY,
        *ORIGIN,
        name="Duplicate provider record",
    )

    def respond(request):
        categories = json.loads(request.content)["categories"]
        features = (
            [duplicate_shelter]
            if categories == [service.SHELTER_CATEGORY]
            else [combined_facility]
        )
        return httpx.Response(200, json=_collection(features))

    requests, _timeouts = _mock_transport(monkeypatch, respond)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert len(requests) == 2
    assert len(facilities) == 1
    assert facilities[0].facility_id == "geo-shared-place"
    assert facilities[0].facility_type == "hospital"
    assert facilities[0].name == "Mapped Hospital"


def test_shelter_query_failure_preserves_combined_facilities_and_logs_safely(
    monkeypatch, caplog
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    hospital = _feature(
        "geo-hospital-kept",
        "healthcare.hospital",
        *ORIGIN,
        name="Mapped Hospital",
    )
    clinic = _feature(
        "geo-clinic-kept",
        "healthcare.clinic_or_praxis",
        *ORIGIN,
        name="Mapped Clinic",
    )

    def respond(request):
        categories = json.loads(request.content)["categories"]
        if categories == [service.SHELTER_CATEGORY]:
            return httpx.Response(503, text="private provider details")
        return httpx.Response(200, json=_collection([hospital, clinic]))

    requests, _timeouts = _mock_transport(monkeypatch, respond)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert len(requests) == 2
    assert [facility.facility_id for facility in facilities] == [
        "geo-clinic-kept",
        "geo-hospital-kept",
    ]
    assert "shelter-only search failed" in caplog.text
    assert "private provider details" not in caplog.text
    assert "test-secret" not in caplog.text


def test_details_enrichment_uses_shared_client_with_bounded_concurrency(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    features = [
        _feature(
            f"geo-details-{index:02}",
            "healthcare.hospital",
            *ORIGIN,
            name=f"Provider name {index}",
            datasource={"raw": {}},
        )
        for index in range(service.PLACE_DETAILS_CONCURRENCY_LIMIT * 2)
    ]
    active_requests = 0
    max_active_requests = 0
    detail_calls = 0
    client_ids = set()

    async def request_places(_api_key, payload):
        return _collection(
            []
            if payload["categories"] == [service.SHELTER_CATEGORY]
            else features
        )

    async def request_details(client, _api_key, place_id):
        nonlocal active_requests, max_active_requests, detail_calls
        client_ids.add(id(client))
        detail_calls += 1
        active_requests += 1
        max_active_requests = max(max_active_requests, active_requests)
        try:
            await asyncio.sleep(0.01)
            return f"Verified {place_id}"
        finally:
            active_requests -= 1

    monkeypatch.setattr(service, "_request_geoapify", request_places)
    monkeypatch.setattr(service, "_request_place_details", request_details)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert detail_calls == len(features)
    assert max_active_requests == service.PLACE_DETAILS_CONCURRENCY_LIMIT
    assert len(client_ids) == 1
    assert all(facility.name.startswith("Verified geo-details-") for facility in facilities)


def test_one_details_failure_does_not_discard_other_enrichment(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    failed = _feature(
        "geo-details-failed",
        "healthcare.hospital",
        *ORIGIN,
        name="Original hospital name",
        datasource={"raw": {}},
    )
    successful = _feature(
        "geo-details-success",
        "healthcare.clinic_or_praxis",
        *ORIGIN,
        name="Original clinic name",
        datasource={"raw": {}},
    )

    async def request_places(_api_key, payload):
        return _collection(
            []
            if payload["categories"] == [service.SHELTER_CATEGORY]
            else [failed, successful]
        )

    async def request_details(_client, _api_key, place_id):
        if place_id == "geo-details-failed":
            raise service.GeoapifyRateLimitError("safe provider error")
        return "Verified clinic name"

    monkeypatch.setattr(service, "_request_geoapify", request_places)
    monkeypatch.setattr(service, "_request_place_details", request_details)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert {facility.facility_id: facility.name for facility in facilities} == {
        "geo-details-failed": "Original hospital name",
        "geo-details-success": "Verified clinic name",
    }


def test_details_deadline_returns_facilities_and_keeps_unfinished_fallback_names(
    monkeypatch, caplog
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    monkeypatch.setattr(service, "PLACE_DETAILS_ENRICHMENT_TIMEOUT_SECONDS", 0.02)
    fast = _feature(
        "a-fast",
        "healthcare.hospital",
        *ORIGIN,
        name="Fast provider name",
        datasource={"raw": {}},
    )
    slow = _feature(
        "b-slow",
        "healthcare.clinic_or_praxis",
        *ORIGIN,
        name="Slow provider name",
        datasource={"raw": {}},
    )

    async def request_places(_api_key, payload):
        return _collection(
            []
            if payload["categories"] == [service.SHELTER_CATEGORY]
            else [fast, slow]
        )

    async def request_details(_client, _api_key, place_id):
        if place_id == "a-fast":
            return "Verified fast name"
        await asyncio.Event().wait()

    monkeypatch.setattr(service, "_request_geoapify", request_places)
    monkeypatch.setattr(service, "_request_place_details", request_details)

    facilities = asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert {facility.facility_id: facility.name for facility in facilities} == {
        "a-fast": "Verified fast name",
        "b-slow": "Slow provider name",
    }
    assert "enrichment exceeded 0.0 seconds" in caplog.text


@pytest.mark.parametrize(
    ("international_names", "details_status", "expected_name"),
    [
        ({"en": "Verified English"}, 200, "Verified English"),
        (None, 200, "Provider name"),
        (None, 404, "Provider name"),
    ],
)
def test_place_details_caches_successful_and_unavailable_names(
    monkeypatch, international_names, details_status, expected_name
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    feature = _feature(
        "geo-cached-name",
        "healthcare.hospital",
        *ORIGIN,
        name="Provider name",
        datasource={"raw": {}},
    )
    details_requests = []

    def respond(request):
        if request.method == "POST":
            return httpx.Response(200, json=_collection([feature]))
        details_requests.append(request)
        if details_status == 404:
            return httpx.Response(404)
        return httpx.Response(
            200, json=_details("geo-cached-name", international_names)
        )

    _mock_transport(monkeypatch, respond)
    first = asyncio.run(service.search_nearby_facilities(*ORIGIN))[0]
    second = asyncio.run(
        service.search_nearby_facilities(ORIGIN[0] + 0.001, ORIGIN[1])
    )[0]

    assert first.name == expected_name
    assert second.name == expected_name
    assert len(details_requests) == 1


@pytest.mark.parametrize("status_code", [401, 429, 503])
def test_place_details_provider_failures_preserve_provider_name_and_retry(
    monkeypatch, status_code
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    feature = _feature(
        "geo-details-failure",
        "healthcare.hospital",
        *ORIGIN,
        name="Provider name",
        datasource={"raw": {}},
    )
    details_requests = []

    def respond(request):
        if request.method == "POST":
            return httpx.Response(200, json=_collection([feature]))
        details_requests.append(request)
        return httpx.Response(status_code, text="private provider error")

    _mock_transport(monkeypatch, respond)
    first = asyncio.run(service.search_nearby_facilities(*ORIGIN))[0]
    second = asyncio.run(
        service.search_nearby_facilities(ORIGIN[0] + 0.001, ORIGIN[1])
    )[0]

    assert first.name == "Provider name"
    assert second.name == "Provider name"
    assert len(details_requests) == 2
    assert "private provider error" not in repr(first.model_dump())


@pytest.mark.parametrize(
    ("latitude", "longitude", "radius_km"),
    [
        (90.1, 0.0, 10.0),
        (0.0, -180.1, 10.0),
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 50.1),
        (float("nan"), 0.0, 10.0),
        (True, 0.0, 10.0),
    ],
)
def test_search_rejects_invalid_coordinates_and_radius(
    latitude, longitude, radius_km
):
    with pytest.raises(ValueError):
        asyncio.run(
            service.search_nearby_facilities(latitude, longitude, radius_km)
        )


def test_search_rejects_missing_api_key_without_request(monkeypatch):
    monkeypatch.delenv(service.API_KEY_ENV, raising=False)
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_collection([]))
    )

    with pytest.raises(
        service.GeoapifyConfigurationError, match="not configured"
    ) as error:
        asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert error.value.code == "geoapify_configuration_error"
    assert requests == []


def test_search_requires_api_key_even_when_result_is_cached(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_collection([]))
    )
    asyncio.run(service.search_nearby_facilities(*ORIGIN))

    monkeypatch.delenv(service.API_KEY_ENV)
    with pytest.raises(service.GeoapifyConfigurationError, match="not configured"):
        asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert len(requests) == 2


@pytest.mark.parametrize(
    ("status_code", "exception_type"),
    [
        (401, service.GeoapifyConfigurationError),
        (403, service.GeoapifyConfigurationError),
        (429, service.GeoapifyRateLimitError),
        (500, service.GeoapifyUnavailableError),
        (503, service.GeoapifyUnavailableError),
        (400, service.GeoapifyRequestError),
    ],
)
def test_search_maps_upstream_statuses_to_safe_errors(
    monkeypatch, status_code, exception_type
):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            status_code, text="private provider response"
        ),
    )

    with pytest.raises(exception_type) as error:
        asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert "private provider response" not in str(error.value)
    assert "test-secret" not in str(error.value)


def test_search_maps_timeout_without_exposing_provider_detail(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")

    def timeout(request):
        raise httpx.ReadTimeout("private timeout detail", request=request)

    _mock_transport(monkeypatch, timeout)

    with pytest.raises(service.GeoapifyTimeoutError, match="timed out") as error:
        asyncio.run(service.search_nearby_facilities(*ORIGIN))

    assert "private timeout detail" not in str(error.value)


@pytest.mark.parametrize(
    "body",
    [
        b"{invalid",
        {"type": "Feature", "features": []},
        {"type": "FeatureCollection", "features": {}},
    ],
)
def test_search_rejects_malformed_responses(monkeypatch, body):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")

    def response(_request):
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, json=body)

    _mock_transport(monkeypatch, response)

    with pytest.raises(service.GeoapifyInvalidResponseError):
        asyncio.run(service.search_nearby_facilities(*ORIGIN))


def test_search_ignores_invalid_geojson_coordinates(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    invalid = _feature(
        "geo-invalid",
        "healthcare.hospital",
        12.0,
        77.0,
    )
    invalid["geometry"]["coordinates"] = [181.0, 91.0]
    _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, json=_collection([invalid])),
    )

    assert asyncio.run(service.search_nearby_facilities(*ORIGIN)) == []


def test_search_caches_successes_for_five_minutes(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    requests, _timeouts = _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, json=_collection([])),
    )
    now = [100.0]
    monkeypatch.setattr(service.time, "monotonic", lambda: now[0])

    asyncio.run(service.search_nearby_facilities(*ORIGIN))
    asyncio.run(service.search_nearby_facilities(*ORIGIN))
    assert len(requests) == 2

    now[0] += service.CACHE_TTL_SECONDS + 1
    asyncio.run(service.search_nearby_facilities(*ORIGIN))
    assert len(requests) == 4


def test_search_cache_is_bounded(monkeypatch):
    monkeypatch.setenv(service.API_KEY_ENV, "test-secret")
    requests, _timeouts = _mock_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, json=_collection([])),
    )

    async def search_unique_origins():
        for index in range(service.MAX_CACHE_ENTRIES + 1):
            await service.search_nearby_facilities(1.0, index / 100.0)

    asyncio.run(search_unique_origins())

    assert len(requests) == 2 * (service.MAX_CACHE_ENTRIES + 1)
    assert len(service._CACHE) == service.MAX_CACHE_ENTRIES
