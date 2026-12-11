"""Provider-neutral schema for mapped nearby facilities."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class NearbyFacility(BaseModel):
    """A mapped facility without inferred operational or capacity data."""

    facility_id: str = Field(..., min_length=1)
    source: Literal["GEOAPIFY", "OPENSTREETMAP"] = "GEOAPIFY"
    facility_type: Literal["hospital", "clinic", "shelter"]
    name: str | None = None
    original_name: str | None = None
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    distance_km: float = Field(..., ge=0.0)
    address: dict[str, str] | None = None
    osm_type: Literal["node", "way", "relation"] | None = None
    osm_id: int | None = Field(default=None, gt=0)


class FacilitySearchOrigin(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class NearbyFacilitiesResponse(BaseModel):
    origin: FacilitySearchOrigin
    radius_km: float = Field(..., gt=0.0)
    facilities: list[NearbyFacility]
    attribution: str = "© Geoapify | © OpenStreetMap contributors"
