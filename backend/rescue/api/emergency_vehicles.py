from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from fastapi import APIRouter, Header, HTTPException, Query

from backend.rescue.models.emergency_vehicle import (
    EmergencyVehicle,
    MAX_GPS_ACCURACY_METERS,
    VehicleGpsSharingState,
    VehicleStatus,
    VehicleType,
)
from backend.rescue.services import emergency_vehicle_service
from backend.rescue.services.emergency_vehicle_service import MAX_DEVICE_CLOCK_SKEW
from backend.rescue.services.vehicle_device_service import (
    authorize_vehicle_device,
    get_provisioned_vehicle_ids,
)

router = APIRouter()


class LegacyEmergencyVehicle(BaseModel):
    """Response shape retained for the existing singular vehicle endpoints."""

    data_source: Literal["DEMO_SEED", "OPERATOR_REGISTERED"]
    vehicle_id: str
    registration_number: str = Field(
        ..., description="Operator-entered identifier; not independently verified."
    )
    vehicle_type: VehicleType
    latitude: float
    longitude: float
    status: str = Field(
        ...,
        description=(
            "Seeded or operator-entered status; not independently verified "
            "real-world availability."
        ),
    )
    capacity: int
    assigned_mission_id: str | None = None
    location_accuracy_m: float | None = None
    location_recorded_at: datetime | None = None
    location_received_at: datetime | None = None
    gps_sharing_state: VehicleGpsSharingState | None = None


class VehicleRegistryResponse(EmergencyVehicle):
    """Vehicle API view with device provisioning and response eligibility."""

    device_provisioned: bool
    eligible_for_response: bool


class VehicleLocationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    accuracy_m: float = Field(
        ..., ge=0.0, le=MAX_GPS_ACCURACY_METERS, allow_inf_nan=False
    )
    recorded_at: datetime

    @field_validator("recorded_at", mode="before")
    @classmethod
    def validate_device_timestamp(cls, value: object) -> datetime:
        if not isinstance(value, str):
            raise ValueError("recorded_at must be an ISO 8601 timestamp.")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("recorded_at must be an ISO 8601 timestamp.") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("recorded_at must include a timezone.")
        return parsed.astimezone(timezone.utc)


class VehicleDeviceAssignment(BaseModel):
    vehicle_id: str


class VehicleStatusUpdate(BaseModel):
    status: VehicleStatus


def _authorize_device(authorization: str | None) -> tuple[str, str]:
    scheme, separator, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not separator or not token or token.strip() != token:
        raise HTTPException(
            status_code=401,
            detail="Valid vehicle device credentials are required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return authorize_vehicle_device(token)
    except PermissionError as exc:
        raise HTTPException(
            status_code=401,
            detail="Valid vehicle device credentials are required.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def _legacy_vehicle(vehicle):
    return LegacyEmergencyVehicle(
        data_source=vehicle.data_source,
        vehicle_id=vehicle.vehicle_id,
        registration_number=vehicle.registration_number,
        vehicle_type=vehicle.vehicle_type,
        latitude=vehicle.latitude,
        longitude=vehicle.longitude,
        status=vehicle.status.value,
        capacity=vehicle.capacity,
        assigned_mission_id=vehicle.assigned_mission_id,
        location_accuracy_m=vehicle.location_accuracy_m,
        location_recorded_at=vehicle.location_recorded_at,
        location_received_at=vehicle.location_received_at,
        gps_sharing_state=vehicle.gps_sharing_state,
    )


def _vehicle_registry_response(
    vehicle: EmergencyVehicle,
    provisioned_vehicle_ids: set[str],
) -> VehicleRegistryResponse:
    return VehicleRegistryResponse(
        **vehicle.model_dump(),
        device_provisioned=vehicle.vehicle_id in provisioned_vehicle_ids,
        eligible_for_response=emergency_vehicle_service.is_vehicle_eligible_for_response(
            vehicle, provisioned_vehicle_ids
        ),
    )


@router.get("/vehicles", response_model=list[VehicleRegistryResponse])
def vehicles() -> list[VehicleRegistryResponse]:
    """Return all registered emergency vehicles."""
    provisioned_vehicle_ids = get_provisioned_vehicle_ids()
    return [
        _vehicle_registry_response(vehicle, provisioned_vehicle_ids)
        for vehicle in emergency_vehicle_service.get_vehicles()
    ]


@router.get(
    "/available-vehicles", response_model=list[VehicleRegistryResponse]
)
def available_vehicles() -> list[VehicleRegistryResponse]:
    """Return vehicles currently available for assignment."""
    provisioned_vehicle_ids = get_provisioned_vehicle_ids()
    return [
        _vehicle_registry_response(vehicle, provisioned_vehicle_ids)
        for vehicle in emergency_vehicle_service.get_available_vehicles()
    ]


@router.get("/vehicles/device", response_model=VehicleDeviceAssignment)
def vehicle_device_assignment(
    authorization: str | None = Header(default=None),
) -> VehicleDeviceAssignment:
    """Return only the vehicle bound to the authenticated device."""
    vehicle_id, _ = _authorize_device(authorization)
    return VehicleDeviceAssignment(vehicle_id=vehicle_id)


@router.post("/vehicles/device/sharing/stop", response_model=EmergencyVehicle)
def stop_vehicle_gps_sharing(
    authorization: str | None = Header(default=None),
) -> EmergencyVehicle:
    """Record that the authenticated device explicitly stopped GPS sharing."""
    vehicle_id, device_id = _authorize_device(authorization)
    try:
        return emergency_vehicle_service.stop_vehicle_gps_sharing(
            vehicle_id,
            device_id=device_id,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail="Emergency vehicle not found.",
        ) from exc


@router.post("/vehicles/{vehicle_id}/location", response_model=EmergencyVehicle)
def update_vehicle_location(
    vehicle_id: str,
    update: VehicleLocationUpdate,
    authorization: str | None = Header(default=None),
) -> EmergencyVehicle:
    """Accept GPS telemetry only from a device provisioned for this vehicle."""
    try:
        emergency_vehicle_service.get_vehicle(vehicle_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Emergency vehicle not found.") from exc

    authorized_vehicle_id, device_id = _authorize_device(authorization)
    if authorized_vehicle_id != vehicle_id:
        raise HTTPException(status_code=403, detail="Device is not authorized for this vehicle.")

    received_at = datetime.now(timezone.utc)
    if update.recorded_at > received_at + MAX_DEVICE_CLOCK_SKEW:
        raise HTTPException(status_code=422, detail="Device timestamp is too far in the future.")
    try:
        return emergency_vehicle_service.update_vehicle_location(
            vehicle_id,
            update.latitude,
            update.longitude,
            accuracy_m=update.accuracy_m,
            recorded_at=update.recorded_at,
            received_at=received_at,
            device_id=device_id,
        )
    except ValueError as exc:
        if "does not exist" in str(exc):
            raise HTTPException(status_code=404, detail="Emergency vehicle not found.") from exc
        raise HTTPException(status_code=409, detail="Location update was rejected.") from exc


@router.post("/vehicles/{vehicle_id}/status", response_model=EmergencyVehicle)
def update_vehicle_status(vehicle_id: str, update: VehicleStatusUpdate) -> EmergencyVehicle:
    """Update a registered vehicle's operational status."""
    try:
        return emergency_vehicle_service.update_vehicle_status(vehicle_id, update.status)
    except ValueError as exc:
        if "does not exist" in str(exc):
            raise HTTPException(
                status_code=404,
                detail="Emergency vehicle not found.",
            ) from exc
        raise HTTPException(
            status_code=422,
            detail="Emergency vehicle status update is invalid.",
        ) from exc


@router.get(
    "/available-vehicle",
    response_model=LegacyEmergencyVehicle,
    summary="Find an available emergency vehicle",
    description=(
        "Return an available emergency vehicle, optionally filtered by vehicle type."
    ),
)
def available_vehicle(
    vehicle_type: VehicleType | None = Query(
        default=None,
        description="Optional vehicle type filter",
    ),
) -> EmergencyVehicle:
    """Return the first available vehicle from the deterministic service collection."""
    vehicles = emergency_vehicle_service.get_available_vehicles(vehicle_type)
    if not vehicles:
        raise HTTPException(status_code=400, detail="no suitable vehicle available")
    return _legacy_vehicle(vehicles[0])


@router.get(
    "/nearest-vehicle",
    response_model=LegacyEmergencyVehicle,
    summary="Find the nearest available emergency vehicle",
    description=(
        "Return the nearest available emergency vehicle to the provided latitude "
        "and longitude, optionally filtered by vehicle type."
    ),
)
def nearest_vehicle(
    latitude: float = Query(
        ..., ge=-90.0, le=90.0, description="Latitude in decimal degrees between -90 and 90"
    ),
    longitude: float = Query(
        ..., ge=-180.0, le=180.0, description="Longitude in decimal degrees between -180 and 180"
    ),
    vehicle_type: VehicleType | None = Query(
        default=None,
        description="Optional vehicle type filter",
    ),
) -> EmergencyVehicle:
    """Return the nearest available vehicle for the requested coordinates."""
    try:
        return _legacy_vehicle(emergency_vehicle_service.get_nearest_available_vehicle(
            latitude, longitude, vehicle_type
        ))
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="No suitable vehicle is available for the requested location.",
        ) from exc