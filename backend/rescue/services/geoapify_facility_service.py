"""Fetch, validate, and briefly cache nearby facilities from Geoapify."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from collections import OrderedDict
from collections.abc import Mapping
from threading import RLock
from typing import Any

import httpx

from backend.rescue.models.nearby_facility import NearbyFacility
from backend.rescue.utils.geo import haversine_km

GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"
GEOAPIFY_PLACE_DETAILS_URL = "https://api.geoapify.com/v2/place-details"
API_KEY_ENV = "GEOGUARDIAN_GEOAPIFY_API_KEY"
REQUEST_TIMEOUT = httpx.Timeout(connect=3.0, read=15.0, write=5.0, pool=3.0)
DEFAULT_RADIUS_KM = 10.0
MAX_RADIUS_KM = 50.0
CACHE_TTL_SECONDS = 300.0
MAX_CACHE_ENTRIES = 128
MAX_RESULTS = 500
DETAILS_CACHE_TTL_SECONDS = 86400.0
DETAILS_UNAVAILABLE_CACHE_TTL_SECONDS = 3600.0
PLACE_DETAILS_CONCURRENCY_LIMIT = 8
PLACE_DETAILS_ENRICHMENT_TIMEOUT_SECONDS = 10.0

FACILITY_CATEGORIES = (
    "healthcare.hospital",
    "healthcare.clinic_or_praxis",
)
SHELTER_CATEGORY = "service.social_facility.shelter"
_FACILITY_CATEGORY_TYPES = (
    ("healthcare.hospital", "hospital"),
    ("healthcare.clinic_or_praxis", "clinic"),
    (SHELTER_CATEGORY, "shelter"),
)
_ADDRESS_FIELDS = (
    "country",
    "state",
    "postcode",
    "city",
    "street",
    "housenumber",
    "formatted",
    "address_line1",
    "address_line2",
)
_LOGGER = logging.getLogger(__name__)
_CACHE: OrderedDict[
    tuple[float, float, float], tuple[float, tuple[NearbyFacility, ...]]
] = OrderedDict()
_CACHE_LOCK = RLock()
_DETAILS_CACHE: OrderedDict[str, tuple[float, str | None]] = OrderedDict()
_DETAILS_CACHE_LOCK = RLock()


class GeoapifyServiceError(Exception):
    """Base class for safe, user-facing Geoapify errors."""


class GeoapifyConfigurationError(GeoapifyServiceError):
    """The Geoapify API key is missing or rejected."""

    code = "geoapify_configuration_error"


class GeoapifyTimeoutError(GeoapifyServiceError):
    """The Geoapify request exceeded its configured timeout."""

    code = "geoapify_timeout"


class GeoapifyRateLimitError(GeoapifyServiceError):
    """Geoapify rate-limited the request."""

    code = "geoapify_rate_limited"


class GeoapifyUnavailableError(GeoapifyServiceError):
    """Geoapify could not serve the request."""

    code = "geoapify_unavailable"


class GeoapifyRequestError(GeoapifyServiceError):
    """Geoapify rejected the request."""

    code = "geoapify_request_rejected"


class GeoapifyInvalidResponseError(GeoapifyServiceError):
    """Geoapify returned malformed or unsupported data."""

    code = "geoapify_invalid_response"


def _is_finite_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _validate_search(latitude: float, longitude: float, radius_km: float) -> None:
    if not _is_finite_number(latitude) or not -90.0 <= latitude <= 90.0:
        raise ValueError("latitude must be between -90 and 90")
    if not _is_finite_number(longitude) or not -180.0 <= longitude <= 180.0:
        raise ValueError("longitude must be between -180 and 180")
    if (
        not _is_finite_number(radius_km)
        or radius_km <= 0.0
        or radius_km > MAX_RADIUS_KM
    ):
        raise ValueError(
            f"radius_km must be greater than 0 and at most {MAX_RADIUS_KM}"
        )


def _api_key() -> str:
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        raise GeoapifyConfigurationError(
            "Geoapify facility search is not configured."
        )
    return key


def _build_request(
    latitude: float,
    longitude: float,
    radius_km: float,
    categories: tuple[str, ...] = FACILITY_CATEGORIES,
) -> dict[str, Any]:
    return {
        "categories": list(categories),
        "filter": {
            "type": "circle",
            "lon": longitude,
            "lat": latitude,
            "radius": radius_km * 1000.0,
        },
        "bias": {"type": "proximity", "lon": longitude, "lat": latitude},
        "limit": MAX_RESULTS,
        "lang": "en",
    }


def _facility_type(categories: Any) -> str | None:
    if not isinstance(categories, list):
        return None

    normalized = {
        category.strip()
        for category in categories
        if isinstance(category, str) and category.strip()
    }
    for category_prefix, facility_type in _FACILITY_CATEGORY_TYPES:
        if any(
            category == category_prefix or category.startswith(category_prefix + ".")
            for category in normalized
        ):
            return facility_type
    return None


def _finite_coordinate(value: Any, minimum: float, maximum: float) -> float | None:
    if not _is_finite_number(value):
        return None
    coordinate = float(value)
    if not minimum <= coordinate <= maximum:
        return None
    return coordinate


def _verified_english_name(properties: Mapping[str, Any]) -> str | None:
    datasource = properties.get("datasource")
    raw = datasource.get("raw") if isinstance(datasource, Mapping) else None
    value = raw.get("name:en") if isinstance(raw, Mapping) else None
    return value.strip() if isinstance(value, str) and value.strip() else None


def _parse_feature(
    feature: Any,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> NearbyFacility | None:
    if not isinstance(feature, Mapping):
        return None

    properties = feature.get("properties")
    geometry = feature.get("geometry")
    if not isinstance(properties, Mapping) or not isinstance(geometry, Mapping):
        return None

    facility_id = properties.get("place_id")
    if not isinstance(facility_id, str) or not facility_id.strip():
        return None

    if geometry.get("type") != "Point":
        return None
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        return None

    facility_longitude = _finite_coordinate(coordinates[0], -180.0, 180.0)
    facility_latitude = _finite_coordinate(coordinates[1], -90.0, 90.0)
    if facility_latitude is None or facility_longitude is None:
        return None

    facility_type = _facility_type(properties.get("categories"))
    if facility_type is None:
        return None

    distance_km = haversine_km(
        latitude, longitude, facility_latitude, facility_longitude
    )
    if distance_km > radius_km:
        return None

    raw_name = properties.get("name")
    original_name = raw_name.strip() if isinstance(raw_name, str) else None
    name = _verified_english_name(properties) or original_name
    address = {
        key: value.strip()
        for key in _ADDRESS_FIELDS
        if isinstance((value := properties.get(key)), str) and value.strip()
    }

    return NearbyFacility(
        facility_id=facility_id.strip(),
        source="GEOAPIFY",
        facility_type=facility_type,
        name=name or None,
        original_name=original_name or None,
        latitude=facility_latitude,
        longitude=facility_longitude,
        distance_km=round(distance_km, 3),
        address=address or None,
    )


def _parse_response(
    data: Any,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> list[NearbyFacility]:
    if (
        not isinstance(data, Mapping)
        or data.get("type") != "FeatureCollection"
        or not isinstance(data.get("features"), list)
    ):
        raise GeoapifyInvalidResponseError(
            "Geoapify returned an invalid facility response."
        )

    facilities: dict[str, NearbyFacility] = {}
    for feature in data["features"]:
        facility = _parse_feature(feature, latitude, longitude, radius_km)
        if facility is not None:
            facilities.setdefault(facility.facility_id, facility)

    return sorted(
        facilities.values(),
        key=lambda facility: (facility.distance_km, facility.facility_id),
    )


def _read_cache(
    key: tuple[float, float, float],
) -> list[NearbyFacility] | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is None:
            return None
        expires_at, facilities = cached
        if expires_at <= now:
            del _CACHE[key]
            return None
        _CACHE.move_to_end(key)
        return [facility.model_copy(deep=True) for facility in facilities]


def _write_cache(
    key: tuple[float, float, float], facilities: list[NearbyFacility]
) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (
            time.monotonic() + CACHE_TTL_SECONDS,
            tuple(facility.model_copy(deep=True) for facility in facilities),
        )
        _CACHE.move_to_end(key)
        while len(_CACHE) > MAX_CACHE_ENTRIES:
            _CACHE.popitem(last=False)


async def _request_geoapify(api_key: str, payload: dict[str, Any]) -> Any:
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(
                GEOAPIFY_PLACES_URL,
                json=payload,
                headers={
                    "Accept": "application/json",
                    "x-api-key": api_key,
                },
            )
    except httpx.TimeoutException as exc:
        raise GeoapifyTimeoutError(
            "The Geoapify facility search timed out. Please try again."
        ) from exc
    except httpx.RequestError as exc:
        raise GeoapifyUnavailableError(
            "The Geoapify facility service is unavailable. Please try again later."
        ) from exc

    if response.status_code in {401, 403}:
        raise GeoapifyConfigurationError(
            "Geoapify rejected the configured API key or project."
        )
    if response.status_code == 429:
        raise GeoapifyRateLimitError(
            "Geoapify is rate-limiting facility searches. Please retry later."
        )
    if 500 <= response.status_code < 600:
        raise GeoapifyUnavailableError(
            "The Geoapify facility service could not complete the search."
        )
    if response.status_code < 200 or response.status_code >= 300:
        raise GeoapifyRequestError(
            "Geoapify rejected the facility search request."
        )

    try:
        return response.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise GeoapifyInvalidResponseError(
            "Geoapify returned an invalid facility response."
        ) from exc


def _read_details_cache(place_id: str) -> tuple[bool, str | None]:
    now = time.monotonic()
    with _DETAILS_CACHE_LOCK:
        cached = _DETAILS_CACHE.get(place_id)
        if cached is None:
            return False, None
        expires_at, name = cached
        if expires_at <= now:
            del _DETAILS_CACHE[place_id]
            return False, None
        _DETAILS_CACHE.move_to_end(place_id)
        return True, name


def _write_details_cache(place_id: str, name: str | None) -> None:
    ttl = (
        DETAILS_CACHE_TTL_SECONDS
        if name is not None
        else DETAILS_UNAVAILABLE_CACHE_TTL_SECONDS
    )
    with _DETAILS_CACHE_LOCK:
        _DETAILS_CACHE[place_id] = (time.monotonic() + ttl, name)
        _DETAILS_CACHE.move_to_end(place_id)
        while len(_DETAILS_CACHE) > MAX_CACHE_ENTRIES:
            _DETAILS_CACHE.popitem(last=False)


def _parse_place_details(data: Any, place_id: str) -> str | None:
    if (
        not isinstance(data, Mapping)
        or data.get("type") != "FeatureCollection"
        or not isinstance(data.get("features"), list)
    ):
        raise GeoapifyInvalidResponseError(
            "Geoapify returned an invalid place details response."
        )
    if not data["features"]:
        return None

    feature = data["features"][0]
    properties = feature.get("properties") if isinstance(feature, Mapping) else None
    if not isinstance(properties, Mapping) or properties.get("place_id") != place_id:
        raise GeoapifyInvalidResponseError(
            "Geoapify returned place details for an unexpected facility."
        )

    names = properties.get("name_international")
    english_name = names.get("en") if isinstance(names, Mapping) else None
    return (
        english_name.strip()
        if isinstance(english_name, str) and english_name.strip()
        else None
    )


async def _request_place_details(
    client: httpx.AsyncClient, api_key: str, place_id: str
) -> str | None:
    try:
        response = await client.get(
            GEOAPIFY_PLACE_DETAILS_URL,
            params={
                "id": place_id,
                "features": "details,details.names",
                "lang": "en",
                "apiKey": api_key,
            },
            headers={"Accept": "application/json"},
        )
    except httpx.TimeoutException:
        raise GeoapifyTimeoutError(
            "The Geoapify place details request timed out."
        )
    except httpx.RequestError:
        raise GeoapifyUnavailableError(
            "The Geoapify place details service is unavailable."
        )

    if response.status_code == 404:
        return None
    if response.status_code in {401, 403}:
        raise GeoapifyConfigurationError(
            "Geoapify rejected the configured API key or project."
        )
    if response.status_code == 429:
        raise GeoapifyRateLimitError(
            "Geoapify is rate-limiting place details requests."
        )
    if 500 <= response.status_code < 600:
        raise GeoapifyUnavailableError(
            "Geoapify could not serve the place details request."
        )
    if response.status_code < 200 or response.status_code >= 300:
        raise GeoapifyRequestError("Geoapify rejected the place details request.")

    try:
        data = response.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise GeoapifyInvalidResponseError(
            "Geoapify returned an invalid place details response."
        ) from exc
    return _parse_place_details(data, place_id)


async def _english_name_from_details(
    api_key: str,
    place_id: str,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
) -> str | None:
    cached, name = _read_details_cache(place_id)
    if cached:
        return name

    async with semaphore:
        try:
            name = await _request_place_details(client, api_key, place_id)
        except GeoapifyServiceError as exc:
            _LOGGER.warning(
                "Could not enrich facility %s with a verified English name (%s).",
                place_id,
                exc.code,
            )
            return None

    _write_details_cache(place_id, name)
    return name


async def _request_shelter_results(
    api_key: str,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> tuple[Any, list[NearbyFacility]]:
    try:
        response = await _request_geoapify(
            api_key,
            _build_request(
                latitude,
                longitude,
                radius_km,
                categories=(SHELTER_CATEGORY,),
            ),
        )
        facilities = _parse_response(response, latitude, longitude, radius_km)
    except GeoapifyServiceError as exc:
        _LOGGER.warning(
            "Geoapify shelter-only search failed; preserving combined results (%s).",
            exc.code,
        )
        return None, []
    return response, facilities


async def _enrich_facility_names(
    api_key: str,
    facilities: list[NearbyFacility],
    raw_properties_by_id: Mapping[str, Mapping[str, Any]],
) -> list[NearbyFacility]:
    place_ids = [
        facility.facility_id
        for facility in facilities
        if _verified_english_name(
            raw_properties_by_id.get(facility.facility_id, {})
        )
        is None
    ]
    if not place_ids:
        return facilities

    deadline = (
        asyncio.get_running_loop().time()
        + PLACE_DETAILS_ENRICHMENT_TIMEOUT_SECONDS
    )
    semaphore = asyncio.Semaphore(PLACE_DETAILS_CONCURRENCY_LIMIT)
    names_by_id: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        tasks = {
            place_id: asyncio.create_task(
                _english_name_from_details(
                    api_key, place_id, client, semaphore
                )
            )
            for place_id in place_ids
        }
        remaining = max(0.0, deadline - asyncio.get_running_loop().time())
        completed, pending = await asyncio.wait(
            tasks.values(),
            timeout=remaining,
        )
        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            _LOGGER.warning(
                "Geoapify Place Details enrichment exceeded %.1f seconds; "
                "using provider names for %d unfinished facilities.",
                PLACE_DETAILS_ENRICHMENT_TIMEOUT_SECONDS,
                len(pending),
            )

        for place_id, task in tasks.items():
            if task not in completed or task.cancelled():
                continue
            try:
                name = task.result()
            except GeoapifyServiceError as exc:
                _LOGGER.warning(
                    "Could not enrich facility %s with a verified English name (%s).",
                    place_id,
                    exc.code,
                )
                continue
            if name is not None:
                names_by_id[place_id] = name

    return [
        facility.model_copy(update={"name": names_by_id[facility.facility_id]})
        if facility.facility_id in names_by_id
        else facility
        for facility in facilities
    ]


async def search_nearby_facilities(
    latitude: float,
    longitude: float,
    radius_km: float = DEFAULT_RADIUS_KM,
) -> list[NearbyFacility]:
    """Find nearby mapped hospitals, clinics, and shelters."""
    _validate_search(latitude, longitude, radius_km)
    api_key = _api_key()
    cache_key = (latitude, longitude, radius_km)
    cached = _read_cache(cache_key)
    if cached is not None:
        return cached

    combined_response, shelter_result = await asyncio.gather(
        _request_geoapify(
            api_key, _build_request(latitude, longitude, radius_km)
        ),
        _request_shelter_results(api_key, latitude, longitude, radius_km),
        return_exceptions=True,
    )
    if isinstance(combined_response, BaseException):
        raise combined_response
    if isinstance(shelter_result, BaseException):
        raise shelter_result
    response = combined_response
    shelter_response, shelter_facilities = shelter_result
    combined_facilities = _parse_response(response, latitude, longitude, radius_km)

    facilities_by_id = {
        facility.facility_id: facility for facility in combined_facilities
    }
    for facility in shelter_facilities:
        facilities_by_id.setdefault(facility.facility_id, facility)
    facilities = sorted(
        facilities_by_id.values(),
        key=lambda facility: (facility.distance_km, facility.facility_id),
    )

    raw_properties_by_id: dict[str, Mapping[str, Any]] = {}
    response_features = list(response["features"])
    if isinstance(shelter_response, Mapping) and isinstance(
        shelter_response.get("features"), list
    ):
        response_features.extend(shelter_response["features"])
    for feature in response_features:
        if not isinstance(feature, Mapping):
            continue
        properties = feature.get("properties")
        place_id = (
            properties.get("place_id") if isinstance(properties, Mapping) else None
        )
        if isinstance(place_id, str):
            existing_properties = raw_properties_by_id.get(place_id)
            if existing_properties is None or (
                _verified_english_name(existing_properties) is None
                and _verified_english_name(properties) is not None
            ):
                raw_properties_by_id[place_id] = properties
    facilities = await _enrich_facility_names(
        api_key, facilities, raw_properties_by_id
    )
    _write_cache(cache_key, facilities)
    return facilities
