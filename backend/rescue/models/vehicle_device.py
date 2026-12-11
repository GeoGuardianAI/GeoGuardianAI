"""Private persistence model for vehicle-device credentials."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator


class VehicleDeviceCredential(BaseModel):
    """A device credential hash bound to one vehicle; never an API response model."""

    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(..., min_length=1)
    vehicle_id: str = Field(..., min_length=1)
    credential_hash: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    label: str | None = Field(default=None, max_length=100)
    created_at: datetime
    revoked_at: datetime | None = None

    @field_validator("created_at", "revoked_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Credential timestamps must include a timezone.")
        return value.astimezone(timezone.utc)
