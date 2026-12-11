"""Response models for nearby facilities sourced from OpenStreetMap."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class OSMFacility(BaseModel):
    """A mapped facility with no inferred operational or capacity data."""

    osm_type: Literal["node", "way", "relation"]
    osm_id: int = Field(..., gt=0)
    source: Literal["OPENSTREETMAP"] = "OPENSTREETMAP"
    name: str | None = None
    facility_type: Literal["hospital", "clinic", "shelter"]
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    distance_km: float = Field(..., ge=0.0)
    address: dict[str, str] = Field(default_factory=dict)


class FacilitySearchOrigin(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class NearbyFacilitiesResponse(BaseModel):
    origin: FacilitySearchOrigin
    radius_km: float = Field(..., gt=0.0)
    facilities: list[OSMFacility]
    attribution: str = "© OpenStreetMap contributors"
