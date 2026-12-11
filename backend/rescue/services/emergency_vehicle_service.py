"""Emergency vehicle registry and lookup services for rescue operations."""

from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

from backend.rescue.models.emergency_vehicle import (
    EmergencyVehicle,
    MAX_GPS_ACCURACY_METERS,
    VehicleGpsSharingState,
    VehicleStatus,
    VehicleType,
)
from backend.rescue.models.audit_event import AuditEventType
from backend.rescue.persistence import load_or_seed, load_records, persist_state, transaction
from backend.rescue.services.audit_service import create_audit_event
from backend.rescue.utils.geo import haversine_km

MAX_DEVICE_CLOCK_SKEW = timedelta(minutes=5)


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


def register_vehicle_profile(
    *,
    vehicle_id: str,
    name: str,
    registration_number: str,
    vehicle_type: VehicleType | str,
    latitude: float,
    longitude: float,
    status: VehicleStatus | str,
    capacity: int,
) -> EmergencyVehicle:
    """Persist an operator-entered profile without synthetic field defaults."""
    vehicle = EmergencyVehicle(
        data_source="OPERATOR_REGISTERED",
        vehicle_id=vehicle_id.strip(),
        name=name.strip(),
        registration_number=registration_number.strip(),
        vehicle_type=vehicle_type,
        latitude=latitude,
        longitude=longitude,
        status=status,
        capacity=capacity,
    )
    if not vehicle.vehicle_id or not vehicle.name or not vehicle.registration_number:
        raise ValueError("Vehicle ID, name, and registration number are required.")

    with transaction() as connection:
        vehicles = load_records(connection, "vehicles", EmergencyVehicle)
        if any(item.vehicle_id == vehicle.vehicle_id for item in vehicles):
            raise ValueError("A vehicle with this ID already exists.")
        if any(
            item.registration_number.casefold() == vehicle.registration_number.casefold()
            for item in vehicles
        ):
            raise ValueError("A vehicle with this registration number already exists.")
        vehicles.append(vehicle)
        persist_state({"vehicles": vehicles})
    _replace_vehicle_cache(vehicles)
    return get_vehicle(vehicle.vehicle_id)


def demo_vehicle_operations_enabled() -> bool:
    return os.environ.get(
        "GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", ""
    ).strip().lower() in {"1", "true", "yes", "on"}


def is_vehicle_eligible_for_response(
    vehicle: EmergencyVehicle,
    provisioned_vehicle_ids: set[str] | None = None,
) -> bool:
    """Require a registered profile and active device, except in explicit demo mode."""
    if vehicle.data_source == "DEMO_SEED":
        return demo_vehicle_operations_enabled()
    if provisioned_vehicle_ids is None:
        from backend.rescue.services.vehicle_device_service import (
            get_provisioned_vehicle_ids,
        )

        provisioned_vehicle_ids = get_provisioned_vehicle_ids()
    return vehicle.vehicle_id in provisioned_vehicle_ids


def get_available_vehicles(
    vehicle_type: VehicleType | None = None,
) -> list[EmergencyVehicle]:
    """Return eligible, available vehicles in stable registry order."""
    from backend.rescue.services.vehicle_device_service import (
        get_provisioned_vehicle_ids,
    )

    provisioned_vehicle_ids = get_provisioned_vehicle_ids()
    return [
        vehicle
        for vehicle in _VEHICLES
        if vehicle.status == VehicleStatus.AVAILABLE
        and (vehicle_type is None or vehicle.vehicle_type == vehicle_type)
        and is_vehicle_eligible_for_response(vehicle, provisioned_vehicle_ids)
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
    *,
    accuracy_m: float | None = None,
    recorded_at: datetime | None = None,
    received_at: datetime | None = None,
    device_id: str | None = None,
) -> EmergencyVehicle:
    """Update a vehicle's validated geographic location."""
    if not math.isfinite(latitude) or not -90.0 <= latitude <= 90.0:
        raise ValueError("Latitude is invalid.")
    if not math.isfinite(longitude) or not -180.0 <= longitude <= 180.0:
        raise ValueError("Longitude is invalid.")
    if accuracy_m is not None and (
        not math.isfinite(accuracy_m)
        or accuracy_m < 0
        or accuracy_m > MAX_GPS_ACCURACY_METERS
    ):
        raise ValueError("GPS accuracy is invalid.")

    server_received_at = received_at or datetime.now(timezone.utc)
    if server_received_at.tzinfo is None or server_received_at.utcoffset() is None:
        raise ValueError("Server received timestamp must include a timezone.")
    server_received_at = server_received_at.astimezone(timezone.utc)
    if recorded_at is not None:
        if recorded_at.tzinfo is None or recorded_at.utcoffset() is None:
            raise ValueError("Device timestamp must include a timezone.")
        recorded_at = recorded_at.astimezone(timezone.utc)
        if recorded_at > server_received_at + MAX_DEVICE_CLOCK_SKEW:
            raise ValueError("Device timestamp is too far in the future.")

    with transaction() as connection:
        vehicles = load_records(connection, "vehicles", EmergencyVehicle)
        vehicle = next((item for item in vehicles if item.vehicle_id == vehicle_id), None)
        if vehicle is None:
            raise ValueError(f"Emergency vehicle '{vehicle_id}' does not exist")
        if (
            recorded_at is not None
            and vehicle.location_recorded_at is not None
            and recorded_at <= vehicle.location_recorded_at
        ):
            raise ValueError("Device timestamp is not newer than the last location.")
        original_location = (vehicle.latitude, vehicle.longitude)
        vehicle.latitude = latitude
        vehicle.longitude = longitude
        vehicle.location_accuracy_m = accuracy_m
        vehicle.location_recorded_at = recorded_at
        vehicle.location_received_at = server_received_at
        vehicle.gps_sharing_state = VehicleGpsSharingState.SHARING
        persist_state(
            {"vehicles": vehicles},
            audit_events=[
                create_audit_event(
                    AuditEventType.VEHICLE_LOCATION_CHANGED,
                    vehicle_id=vehicle_id,
                    mission_id=vehicle.current_mission_id,
                    actor=(
                        f"vehicle-device:{device_id}"
                        if device_id is not None
                        else "system/unspecified"
                    ),
                    summary={
                        "latitude_before": original_location[0],
                        "longitude_before": original_location[1],
                        "latitude_after": latitude,
                        "longitude_after": longitude,
                        "accuracy_m": accuracy_m,
                        "device_recorded_at": (
                            recorded_at.isoformat() if recorded_at is not None else None
                        ),
                        "server_received_at": server_received_at.isoformat(),
                    },
                )
            ],
        )
    _replace_vehicle_cache(vehicles)
    return get_vehicle(vehicle_id)


def stop_vehicle_gps_sharing(
    vehicle_id: str,
    *,
    device_id: str,
) -> EmergencyVehicle:
    """Record an authenticated device's explicit GPS sharing stop."""
    with transaction() as connection:
        vehicles = load_records(connection, "vehicles", EmergencyVehicle)
        vehicle = next((item for item in vehicles if item.vehicle_id == vehicle_id), None)
        if vehicle is None:
            raise ValueError(f"Emergency vehicle '{vehicle_id}' does not exist")

        if vehicle.gps_sharing_state != VehicleGpsSharingState.STOPPED:
            previous_state = (
                vehicle.gps_sharing_state.value
                if vehicle.gps_sharing_state is not None
                else "UNKNOWN"
            )
            vehicle.gps_sharing_state = VehicleGpsSharingState.STOPPED
            persist_state(
                {"vehicles": vehicles},
                audit_events=[
                    create_audit_event(
                        AuditEventType.VEHICLE_GPS_SHARING_STOPPED,
                        vehicle_id=vehicle_id,
                        mission_id=vehicle.current_mission_id,
                        actor=f"vehicle-device:{device_id}",
                        summary={
                            "gps_sharing_state_before": previous_state,
                            "gps_sharing_state_after": VehicleGpsSharingState.STOPPED.value,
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