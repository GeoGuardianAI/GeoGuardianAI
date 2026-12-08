"""Emergency vehicle service for the Resource & Rescue Management module.

Provides deterministic in-memory vehicle data and lookup helpers for
available emergency vehicles.
"""

from __future__ import annotations

from backend.rescue.models.emergency_vehicle import (
    EmergencyVehicle,
    VehicleStatus,
    VehicleType,
)
from backend.rescue.models.audit_event import AuditEventType
from backend.rescue.persistence import load_or_seed, load_records, persist_state, transaction
from backend.rescue.services.audit_service import create_audit_event
from backend.rescue.utils.geo import haversine_km


# Deterministic, realistic Bengaluru-area mock emergency vehicles for local testing.
# The list order is used as a stable tie-breaker when distances match.
_VEHICLES: list[EmergencyVehicle] = [
    EmergencyVehicle(
        vehicle_id="ambulance-blr-01",
        name="Bengaluru Central Ambulance",
        registration_number="KA-01-EM-101",
        vehicle_type=VehicleType.AMBULANCE,
        latitude=12.9716,
        longitude=77.5946,
        status=VehicleStatus.AVAILABLE,
        capacity=4,
    ),
    EmergencyVehicle(
        vehicle_id="firetruck-la-01",
        name="Bengaluru East Fire Response",
        registration_number="KA-03-FR-202",
        vehicle_type=VehicleType.FIRE_TRUCK,
        latitude=12.9856,
        longitude=77.6050,
        status=VehicleStatus.AVAILABLE,
        capacity=6,
    ),
    EmergencyVehicle(
        vehicle_id="rescue-chi-01",
        name="Bengaluru North Urban Rescue",
        registration_number="KA-04-RS-303",
        vehicle_type=VehicleType.RESCUE_VEHICLE,
        latitude=13.0205,
        longitude=77.6400,
        status=VehicleStatus.AVAILABLE,
        capacity=8,
    ),
    EmergencyVehicle(
        vehicle_id="supply-hou-01",
        name="Bengaluru Relief Supply Truck",
        registration_number="KA-05-SU-404",
        vehicle_type=VehicleType.SUPPLY_TRUCK,
        latitude=12.9352,
        longitude=77.6245,
        status=VehicleStatus.AVAILABLE,
        capacity=120,
    ),
    EmergencyVehicle(
        vehicle_id="ambulance-mia-02",
        name="Bengaluru South Ambulance 02",
        registration_number="KA-06-EM-505",
        vehicle_type=VehicleType.AMBULANCE,
        latitude=12.9081,
        longitude=77.6476,
        status=VehicleStatus.IN_TRANSIT,
        capacity=4,
        assigned_mission_id="mission-2001",
        current_mission_id="mission-2001",
    ),
    EmergencyVehicle(
        vehicle_id="rescue-den-02",
        name="Bengaluru West Rescue 02",
        registration_number="KA-07-RS-606",
        vehicle_type=VehicleType.RESCUE_VEHICLE,
        latitude=12.9568,
        longitude=77.5195,
        status=VehicleStatus.MAINTENANCE,
        capacity=10,
    ),
]
_VEHICLES = load_or_seed("vehicles", _VEHICLES, EmergencyVehicle)


def get_available_vehicles(
    vehicle_type: VehicleType | None = None,
) -> list[EmergencyVehicle]:
    """Return available vehicles, optionally filtered by vehicle type.

    Only vehicles whose status is ``AVAILABLE`` are returned. The original
    in-memory order is preserved for deterministic results.
    """
    return [
        vehicle
        for vehicle in _VEHICLES
        if vehicle.status == VehicleStatus.AVAILABLE
        and (vehicle_type is None or vehicle.vehicle_type == vehicle_type)
    ]


def get_vehicles() -> list[EmergencyVehicle]:
    """Return all registered emergency vehicles in stable registry order."""
    return list(_VEHICLES)


def get_vehicle(vehicle_id: str) -> EmergencyVehicle:
    """Return a registered vehicle or raise a clear not-found error."""
    for vehicle in _VEHICLES:
        if vehicle.vehicle_id == vehicle_id:
            return vehicle
    raise ValueError(f"Emergency vehicle '{vehicle_id}' does not exist")


def update_vehicle_location(
    vehicle_id: str,
    latitude: float,
    longitude: float,
) -> EmergencyVehicle:
    """Update a vehicle's validated geographic location."""
    with transaction() as connection:
        vehicles = load_records(connection, "vehicles", EmergencyVehicle)
        vehicle = next((item for item in vehicles if item.vehicle_id == vehicle_id), None)
        if vehicle is None:
            raise ValueError(f"Emergency vehicle '{vehicle_id}' does not exist")
        original_location = (vehicle.latitude, vehicle.longitude)
        vehicle.latitude = latitude
        vehicle.longitude = longitude
        persist_state(
            {"vehicles": vehicles},
            audit_events=[
                create_audit_event(
                    AuditEventType.VEHICLE_LOCATION_CHANGED,
                    vehicle_id=vehicle_id,
                    summary={
                        "latitude_before": original_location[0],
                        "longitude_before": original_location[1],
                        "latitude_after": latitude,
                        "longitude_after": longitude,
                    },
                )
            ],
        )
    _replace_vehicle_cache(vehicles)
    return get_vehicle(vehicle_id)


def update_vehicle_status(
    vehicle_id: str,
    status: VehicleStatus | str,
) -> EmergencyVehicle:
    """Update a vehicle's operational status."""
    resolved_status = VehicleStatus(status)
    from backend.rescue.services.allocation_service import _MISSION_ALLOCATION_LOCK

    with _MISSION_ALLOCATION_LOCK:
        with transaction() as connection:
            vehicles = load_records(connection, "vehicles", EmergencyVehicle)
            vehicle = next(
                (item for item in vehicles if item.vehicle_id == vehicle_id), None
            )
            if vehicle is None:
                raise ValueError(f"Emergency vehicle '{vehicle_id}' does not exist")
            if (
                (vehicle.assigned_mission_id is not None or vehicle.current_mission_id is not None)
                and resolved_status != vehicle.status
            ):
                raise ValueError(
                    "Vehicle status is managed by its active mission."
                )
            original_status = vehicle.status
            vehicle.status = resolved_status
            persist_state(
                {"vehicles": vehicles},
                audit_events=[
                    create_audit_event(
                        AuditEventType.VEHICLE_STATUS_CHANGED,
                        vehicle_id=vehicle_id,
                        summary={
                            "from_status": original_status.value,
                            "to_status": vehicle.status.value,
                        },
                    )
                ],
            )
    _replace_vehicle_cache(vehicles)
    return get_vehicle(vehicle_id)


def _replace_vehicle_cache(vehicles: list[EmergencyVehicle]) -> None:
    current = {item.vehicle_id: item for item in _VEHICLES}
    refreshed = []
    for item in vehicles:
        cached = current.get(item.vehicle_id)
        if cached is None:
            refreshed.append(item)
            continue
        for field_name, value in item:
            setattr(cached, field_name, value)
        refreshed.append(cached)
    _VEHICLES[:] = refreshed


def get_nearest_available_vehicle(
    latitude: float,
    longitude: float,
    vehicle_type: VehicleType | None = None,
) -> EmergencyVehicle:
    """Return the nearest available vehicle to the supplied coordinates.

    Args:
        latitude: Query latitude in decimal degrees.
        longitude: Query longitude in decimal degrees.
        vehicle_type: Optional vehicle type filter.

    Raises:
        ValueError: If coordinates are outside valid geographic bounds or no
            available vehicle matches the optional type filter.
    """
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError("latitude must be between -90 and 90")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError("longitude must be between -180 and 180")

    available_vehicles = get_available_vehicles(vehicle_type)
    if not available_vehicles:
        raise ValueError("no suitable vehicle available")

    return min(
        available_vehicles,
        key=lambda vehicle: haversine_km(
            latitude, longitude, vehicle.latitude, vehicle.longitude
        ),
    )