"""Shelter service for the Resource & Rescue Management module.

Provides a deterministic in-memory collection of mock shelters and a helper
to find the nearest shelter with emergency availability and open capacity.
"""

from __future__ import annotations

from threading import RLock

from backend.rescue.models.shelter import EmergencyShelter, Shelter, ShelterStatus
from backend.rescue.persistence import (
    load_or_seed,
    load_records,
    persist_state,
    transaction,
)
from backend.rescue.utils.geo import haversine_km


_SHELTER_LOCK = RLock()

# Deterministic, realistic mock shelters for local testing.
# The list order is used as a stable tie-breaker when distances match.
_SHELTERS: list[Shelter] = [
    Shelter(
        shelter_id="shelter-nyc-01",
        name="Lower Manhattan Community Shelter",
        latitude=40.7128,
        longitude=-74.0060,
        capacity=300,
        occupied=180,
        emergency_available=True,
    ),
    Shelter(
        shelter_id="shelter-la-01",
        name="Los Angeles Civic Relief Center",
        latitude=34.0522,
        longitude=-118.2437,
        capacity=250,
        occupied=250,
        emergency_available=True,
    ),
    Shelter(
        shelter_id="shelter-chi-01",
        name="Chicago Westside Emergency Shelter",
        latitude=41.8781,
        longitude=-87.6298,
        capacity=220,
        occupied=90,
        emergency_available=False,
    ),
    Shelter(
        shelter_id="shelter-hou-01",
        name="Houston Flood Evacuation Shelter",
        latitude=29.7604,
        longitude=-95.3698,
        capacity=400,
        occupied=275,
        emergency_available=True,
    ),
    Shelter(
        shelter_id="shelter-mia-01",
        name="Miami Bay Emergency Shelter",
        latitude=25.7617,
        longitude=-80.1918,
        capacity=180,
        occupied=60,
        emergency_available=True,
    ),
]
_SHELTERS = load_or_seed("shelters", _SHELTERS, Shelter)

_EMERGENCY_SHELTERS: list[EmergencyShelter] = [
    EmergencyShelter(
        shelter_id="shelter-blr-01",
        name="Bengaluru East Community Relief Center",
        latitude=12.9856,
        longitude=77.6050,
        capacity=500,
        available_capacity=220,
        status=ShelterStatus.ACCEPTING_EVACUEES,
    ),
    EmergencyShelter(
        shelter_id="shelter-blr-02",
        name="Bengaluru South Sports Complex Shelter",
        latitude=12.9352,
        longitude=77.6245,
        capacity=350,
        available_capacity=140,
        status=ShelterStatus.ACCEPTING_EVACUEES,
    ),
    EmergencyShelter(
        shelter_id="shelter-blr-03",
        name="Bengaluru North Civic Evacuation Hall",
        latitude=13.0205,
        longitude=77.6400,
        capacity=280,
        available_capacity=0,
        status=ShelterStatus.FULL,
    ),
    EmergencyShelter(
        shelter_id="shelter-blr-04",
        name="Bengaluru West Relief School",
        latitude=12.9568,
        longitude=77.5195,
        capacity=240,
        available_capacity=80,
        status=ShelterStatus.CLOSED,
    ),
]
_EMERGENCY_SHELTERS = load_or_seed(
    "emergency_shelters", _EMERGENCY_SHELTERS, EmergencyShelter
)


def _normalize_legacy_shelter(shelter: Shelter) -> EmergencyShelter:
    available_capacity = shelter.available_spaces
    status = (
        ShelterStatus.CLOSED
        if not shelter.emergency_available
        else ShelterStatus.FULL
        if available_capacity == 0
        else ShelterStatus.ACCEPTING_EVACUEES
    )
    return EmergencyShelter(
        shelter_id=shelter.shelter_id,
        name=shelter.name,
        latitude=shelter.latitude,
        longitude=shelter.longitude,
        capacity=shelter.capacity,
        available_capacity=available_capacity,
        status=status,
    )


def _all_shelters() -> list[EmergencyShelter]:
    return [
        *(_normalize_legacy_shelter(shelter) for shelter in _SHELTERS),
        *(shelter.model_copy(deep=True) for shelter in _EMERGENCY_SHELTERS),
    ]


def get_shelters() -> list[EmergencyShelter]:
    """Return both persisted shelter registries in one normalized API shape."""
    return _all_shelters()


def get_available_shelters() -> list[EmergencyShelter]:
    """Return shelters accepting evacuees with open capacity."""
    return [
        shelter
        for shelter in _all_shelters()
        if shelter.status in {ShelterStatus.ACCEPTING_EVACUEES, ShelterStatus.AVAILABLE}
        and shelter.available_capacity > 0
    ]


def get_emergency_shelter(shelter_id: str) -> EmergencyShelter:
    """Return a shelter by ID using the normalized public representation."""
    for shelter in get_shelters():
        if shelter.shelter_id == shelter_id:
            return shelter
    raise ValueError(f"Emergency shelter '{shelter_id}' does not exist")


def update_available_capacity(shelter_id: str, available_capacity: int) -> EmergencyShelter:
    """Update either persisted shelter schema without exceeding total capacity."""
    with _SHELTER_LOCK:
        with transaction() as connection:
            legacy_shelters = load_records(connection, "shelters", Shelter)
            emergency_shelters = load_records(
                connection, "emergency_shelters", EmergencyShelter
            )
            legacy = next(
                (item for item in legacy_shelters if item.shelter_id == shelter_id),
                None,
            )
            if legacy is not None:
                if not 0 <= available_capacity <= legacy.capacity:
                    raise ValueError("available_capacity must be between 0 and capacity")
                legacy.occupied = legacy.capacity - available_capacity
                persist_state({"shelters": legacy_shelters})
                updated = _normalize_legacy_shelter(legacy)
            else:
                shelter = next(
                    (
                        item
                        for item in emergency_shelters
                        if item.shelter_id == shelter_id
                    ),
                    None,
                )
                if shelter is None:
                    raise ValueError(f"Emergency shelter '{shelter_id}' does not exist")
                if not 0 <= available_capacity <= shelter.capacity:
                    raise ValueError("available_capacity must be between 0 and capacity")

                shelter.available_capacity = available_capacity
                if available_capacity == 0 and shelter.status != ShelterStatus.CLOSED:
                    shelter.status = ShelterStatus.FULL
                elif available_capacity > 0 and shelter.status == ShelterStatus.FULL:
                    shelter.status = ShelterStatus.ACCEPTING_EVACUEES
                persist_state({"emergency_shelters": emergency_shelters})
                updated = shelter.model_copy(deep=True)

        _SHELTERS[:] = legacy_shelters
        _EMERGENCY_SHELTERS[:] = emergency_shelters
        return updated


def get_nearest_available_shelter(
    latitude: float, longitude: float
) -> tuple[EmergencyShelter, float]:
    """Return the nearest open shelter from both registries and its distance."""
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError("latitude must be between -90 and 90")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError("longitude must be between -180 and 180")

    suitable_shelters = get_available_shelters()
    if not suitable_shelters:
        raise ValueError("no suitable shelter available")

    shelter = min(
        suitable_shelters,
        key=lambda item: haversine_km(latitude, longitude, item.latitude, item.longitude),
    )
    return shelter, haversine_km(
        latitude, longitude, shelter.latitude, shelter.longitude
    )


def get_nearest_available_emergency_shelter(
    latitude: float, longitude: float
) -> tuple[EmergencyShelter, float]:
    """Return the nearest accepting shelter and its distance in kilometres."""
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError("latitude must be between -90 and 90")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError("longitude must be between -180 and 180")

    available_shelters = get_available_shelters()
    if not available_shelters:
        raise ValueError("no suitable shelter available")

    shelter = min(
        available_shelters,
        key=lambda item: haversine_km(latitude, longitude, item.latitude, item.longitude),
    )
    return shelter, haversine_km(latitude, longitude, shelter.latitude, shelter.longitude)


def get_nearest_shelter(latitude: float, longitude: float) -> Shelter:
    """Return the nearest suitable shelter to the given coordinates.

    A suitable shelter is accepting emergencies and has at least one
    available space. Ties are resolved by the order of the in-memory list.

    Args:
        latitude: Query latitude in decimal degrees.
        longitude: Query longitude in decimal degrees.

    Raises:
        ValueError: If coordinates are out of range or no suitable shelter is
            available.
    """
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError("latitude must be between -90 and 90")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError("longitude must be between -180 and 180")

    suitable_shelters = [
        shelter
        for shelter in _SHELTERS
        if shelter.emergency_available and shelter.available_spaces > 0
    ]
    if not suitable_shelters:
        raise ValueError("no suitable shelter available")

    return min(
        suitable_shelters,
        key=lambda shelter: haversine_km(
            latitude, longitude, shelter.latitude, shelter.longitude
        ),
    )