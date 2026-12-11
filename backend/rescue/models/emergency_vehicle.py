"""Pydantic models for emergency vehicle definitions."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

MAX_GPS_ACCURACY_METERS = 1000.0


class VehicleType(str, Enum):
    """Operational category for an emergency vehicle."""

    AMBULANCE = "AMBULANCE"
    FIRE_TRUCK = "FIRE_TRUCK"
    RESCUE_VEHICLE = "RESCUE_VEHICLE"
    SUPPLY_TRUCK = "SUPPLY_TRUCK"


class VehicleStatus(str, Enum):
    """Current operational status of an emergency vehicle."""

    AVAILABLE = "AVAILABLE"
    ASSIGNED = "ASSIGNED"
    IN_TRANSIT = "IN_TRANSIT"
    MAINTENANCE = "MAINTENANCE"
    UNAVAILABLE = "UNAVAILABLE"


class VehicleGpsSharingState(str, Enum):
    """Last explicitly observed GPS sharing state, independent of freshness."""

    SHARING = "SHARING"
    STOPPED = "STOPPED"


class EmergencyVehicle(BaseModel):
    """Represents an emergency vehicle with location and mission status."""

    data_source: Literal["DEMO_SEED", "OPERATOR_REGISTERED"] = Field(
        default="DEMO_SEED",
        description=(
            "DEMO_SEED records are test data; OPERATOR_REGISTERED profiles are "
            "operator-entered and are not independently verified."
        ),
    )
    vehicle_id: str = Field(
        ...,
        min_length=1,
        description="Unique emergency vehicle identifier",
    )
    name: str = Field(
        default="Emergency Vehicle",
        min_length=1,
        description="Human-readable emergency vehicle name",
    )
    registration_number: str = Field(
        ...,
        description="Operator-entered identifier; not independently verified.",
    )
    vehicle_type: VehicleType = Field(
        ..., description="Operational category for the vehicle"
    )

    latitude: float = Field(
        ...,
        ge=-90.0,
        le=90.0,
        description="Latitude in decimal degrees (-90 to 90)",
    )
    longitude: float = Field(
        ...,
        ge=-180.0,
        le=180.0,
        description="Longitude in decimal degrees (-180 to 180)",
    )
    location_accuracy_m: float | None = Field(
        default=None,
        ge=0.0,
        le=MAX_GPS_ACCURACY_METERS,
        allow_inf_nan=False,
        description="Accuracy reported with the latest device GPS location, in meters.",
    )
    location_recorded_at: datetime | None = Field(
        default=None,
        description="UTC timestamp recorded by the device for the latest GPS location.",
    )
    location_received_at: datetime | None = Field(
        default=None,
        description="UTC timestamp when the server received the latest location update.",
    )
    gps_sharing_state: VehicleGpsSharingState | None = Field(
        default=None,
        description="Last explicitly observed GPS sharing state; null means unknown.",
    )

    status: VehicleStatus = Field(
        ...,
        description=(
            "Seeded or operator-entered status; not independently verified "
            "real-world availability."
        ),
    )
    capacity: int = Field(..., ge=0, description="Vehicle capacity (>= 0)")
    assigned_mission_id: str | None = Field(
        default=None,
        description="Identifier for the assigned mission, if any",
    )
    current_mission_id: str | None = Field(
        default=None,
        description="Identifier for the current mission, if any",
    )