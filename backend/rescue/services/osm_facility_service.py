"""Fetch, validate, and briefly cache nearby mapped facilities from Overpass."""

from __future__ import annotations

import math
import os
import time
from collections import OrderedDict
from collections.abc import Mapping
from threading import RLock
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.rescue.models.osm_facility import OSMFacility
from backend.rescue.utils.geo import haversine_km

DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_URL_ENV = "GEOGUARDIAN_OVERPASS_URL"
OVERPASS_USER_AGENT_ENV = "GEOGUARDIAN_OVERPASS_USER_AGENT"
DEFAULT_USER_AGENT = "GeoGuardianAI/0.1 (OpenStreetMap Overpass client)"
REQUEST_TIMEOUT = httpx.Timeout(connect=3.0, read=15.0, write=5.0, pool=3.0)
DEFAULT_RADIUS_KM = 10.0
MAX_RADIUS_KM = 50.0
CACHE_TTL_SECONDS = 300.0
MAX_CACHE_ENTRIES = 128

_ADDRESS_TAGS = {
    "addr:country": "country",
    "addr:county": "county",
    "addr:housenumber": "housenumber",
    "addr:postcode": "postcode",
    "addr:state": "state",
    "addr:street": "street",
    "addr:suburb": "suburb",
    "addr:unit": "unit",
    "addr:city": "city",
}
_SHELTER_SOCIAL_FACILITY_VALUES = {"shelter"}
_CACHE: OrderedDict[
    tuple[str, float, float, float], tuple[float, tuple[OSMFacility, ...]]
] = OrderedDict()
_CACHE_LOCK = RLock()


class OverpassServiceError(Exception):
    """Base class for safe, user-facing Overpass errors."""


class OverpassTimeoutError(OverpassServiceError):
    """The Overpass request exceeded its configured timeout."""


class OverpassRateLimitError(OverpassServiceError):
    """The Overpass endpoint rate-limited the request."""


class OverpassUnavailableError(OverpassServiceError):
    """The Overpass endpoint could not serve the request."""


class OverpassInvalidResponseError(OverpassServiceError):
    """The Overpass endpoint returned malformed or unsupported data."""


class OverpassConfigurationError(OverpassServiceError):
    """The configured Overpass endpoint is invalid."""


def _validate_search(latitude: float, longitude: float, radius_km: float) -> None:
    if not math.isfinite(latitude) or not -90.0 <= latitude <= 90.0:
        raise ValueError("latitude must be between -90 and 90")
    if not math.isfinite(longitude) or not -180.0 <= longitude <= 180.0:
        raise ValueError("longitude must be between -180 and 180")
    if (
        not math.isfinite(radius_km)
        or radius_km <= 0.0
        or radius_km > MAX_RADIUS_KM
    ):
        raise ValueError(f"radius_km must be greater than 0 and at most {MAX_RADIUS_KM}")


def _overpass_url() -> str:
    url = os.environ.get(OVERPASS_URL_ENV, DEFAULT_OVERPASS_URL).strip()
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise OverpassConfigurationError(
            "The configured Overpass endpoint is invalid."
        ) from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise OverpassConfigurationError("The configured Overpass endpoint is invalid.")
    return url


def _build_query(latitude: float, longitude: float, radius_km: float) -> str:
    radius_m = int(radius_km * 1000)
    origin_latitude = f"{latitude:.7f}"
    origin_longitude = f"{longitude:.7f}"
    around = f"(around:{radius_m},{origin_latitude},{origin_longitude})"
    return (
        "[out:json][timeout:15];\n"
        "(\n"
        f'  nwr{around}["amenity"~"^(hospital|clinic|shelter)$"];\n'
        f'  nwr{around}["healthcare"~"^(hospital|clinic)$"];\n'
        f'  nwr{around}["emergency"="shelter"];\n'
        f'  nwr{around}["social_facility"="shelter"];\n'
        ");\n"
        "out center tags;"
    )


def _facility_type(tags: Mapping[str, Any]) -> str | None:
    amenity = tags.get("amenity")
    healthcare = tags.get("healthcare")
    emergency = tags.get("emergency")
    social_facility = tags.get("social_facility")
    amenity = amenity.strip().lower() if isinstance(amenity, str) else ""
    healthcare = healthcare.strip().lower() if isinstance(healthcare, str) else ""
    emergency = emergency.strip().lower() if isinstance(emergency, str) else ""
    social_facility = (
        social_facility.strip().lower()
        if isinstance(social_facility, str)
        else ""
    )

    if amenity == "hospital" or healthcare == "hospital":
        return "hospital"
    if amenity == "clinic" or healthcare == "clinic":
        return "clinic"
    if (
        amenity == "shelter"
        or emergency == "shelter"
        or social_facility in _SHELTER_SOCIAL_FACILITY_VALUES
    ):
        return "shelter"
    return None


def _finite_coordinate(value: Any, minimum: float, maximum: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    coordinate = float(value)
    if not math.isfinite(coordinate) or not minimum <= coordinate <= maximum:
        return None
    return coordinate


def _parse_element(
    element: Any,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> OSMFacility | None:
    if not isinstance(element, Mapping):
        return None

    osm_type = element.get("type")
    osm_id = element.get("id")
    if (
        not isinstance(osm_type, str)
        or osm_type not in {"node", "way", "relation"}
        or isinstance(osm_id, bool)
        or not isinstance(osm_id, int)
        or osm_id <= 0
    ):
        return None

    tags = element.get("tags")
    if not isinstance(tags, Mapping):
        return None
    facility_type = _facility_type(tags)
    if facility_type is None:
        return None

    coordinates = element if osm_type == "node" else element.get("center")
    if not isinstance(coordinates, Mapping):
        return None
    facility_latitude = _finite_coordinate(coordinates.get("lat"), -90.0, 90.0)
    facility_longitude = _finite_coordinate(coordinates.get("lon"), -180.0, 180.0)
    if facility_latitude is None or facility_longitude is None:
        return None

    distance_km = haversine_km(
        latitude, longitude, facility_latitude, facility_longitude
    )
    if distance_km > radius_km:
        return None

    raw_name = tags.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else None
    address = {
        response_key: value.strip()
        for tag_key, response_key in _ADDRESS_TAGS.items()
        if isinstance((value := tags.get(tag_key)), str) and value.strip()
    }

    return OSMFacility(
        osm_type=osm_type,
        osm_id=osm_id,
        name=name or None,
        facility_type=facility_type,
        latitude=facility_latitude,
        longitude=facility_longitude,
        distance_km=round(distance_km, 3),
        address=address,
    )


def _parse_response(
    data: Any,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> list[OSMFacility]:
    if not isinstance(data, Mapping) or not isinstance(data.get("elements"), list):
        raise OverpassInvalidResponseError(
            "The Overpass endpoint returned an invalid response."
        )

    facilities: dict[tuple[str, int], OSMFacility] = {}
    for element in data["elements"]:
        facility = _parse_element(element, latitude, longitude, radius_km)
        if facility is not None:
            facilities.setdefault((facility.osm_type, facility.osm_id), facility)

    return sorted(
        facilities.values(),
        key=lambda facility: (facility.distance_km, facility.osm_type, facility.osm_id),
    )


def _read_cache(
    key: tuple[str, float, float, float],
) -> list[OSMFacility] | None:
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
    key: tuple[str, float, float, float], facilities: list[OSMFacility]
) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (
            time.monotonic() + CACHE_TTL_SECONDS,
            tuple(facility.model_copy(deep=True) for facility in facilities),
        )
        _CACHE.move_to_end(key)
        while len(_CACHE) > MAX_CACHE_ENTRIES:
            _CACHE.popitem(last=False)


async def _request_overpass(
    url: str, query: str
) -> Any:
    user_agent = (
        os.environ.get(OVERPASS_USER_AGENT_ENV, DEFAULT_USER_AGENT).strip()
        or DEFAULT_USER_AGENT
    )
    try:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
            response = await client.post(
                url,
                data={"data": query},
                headers={"Accept": "application/json", "User-Agent": user_agent},
            )
    except httpx.TimeoutException as exc:
        raise OverpassTimeoutError(
            "The Overpass facility search timed out. Please try again."
        ) from exc
    except httpx.RequestError as exc:
        raise OverpassUnavailableError(
            "The Overpass facility service is unavailable. Please try again later."
        ) from exc

    if response.status_code == 429:
        raise OverpassRateLimitError(
            "The Overpass facility service is rate-limiting requests. Please retry later."
        )
    if response.status_code < 200 or response.status_code >= 300:
        raise OverpassUnavailableError(
            "The Overpass facility service could not complete the search."
        )
    try:
        return response.json()
    except (ValueError, UnicodeDecodeError) as exc:
        raise OverpassInvalidResponseError(
            "The Overpass endpoint returned an invalid response."
        ) from exc


async def search_nearby_facilities(
    latitude: float, longitude: float, radius_km: float = DEFAULT_RADIUS_KM
) -> list[OSMFacility]:
    """Find nearby mapped hospitals, clinics, and shelters."""
    _validate_search(latitude, longitude, radius_km)
    url = _overpass_url()
    cache_key = (url, latitude, longitude, radius_km)
    cached = _read_cache(cache_key)
    if cached is not None:
        return cached

    data = await _request_overpass(
        url, _build_query(latitude, longitude, radius_km)
    )
    facilities = _parse_response(data, latitude, longitude, radius_km)
    _write_cache(cache_key, facilities)
    return facilities
