"""API endpoint for Geoapify nearby facility searches."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from backend.rescue.models.nearby_facility import (
    FacilitySearchOrigin,
    NearbyFacilitiesResponse,
)
from backend.rescue.services import geoapify_facility_service

router = APIRouter()


@router.get(
    "/nearby-facilities",
    response_model=NearbyFacilitiesResponse,
    summary="Search Geoapify for nearby hospitals, clinics, and shelters",
    tags=["Facilities"],
)
async def nearby_facilities(
    latitude: float = Query(..., ge=-90.0, le=90.0),
    longitude: float = Query(..., ge=-180.0, le=180.0),
    radius_km: float = Query(
        default=geoapify_facility_service.DEFAULT_RADIUS_KM,
        gt=0.0,
        le=geoapify_facility_service.MAX_RADIUS_KM,
    ),
) -> NearbyFacilitiesResponse:
    try:
        facilities = await geoapify_facility_service.search_nearby_facilities(
            latitude, longitude, radius_km
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_search", "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyTimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyRateLimitError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyInvalidResponseError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyUnavailableError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    except geoapify_facility_service.GeoapifyRequestError as exc:
        raise HTTPException(
            status_code=502,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc

    return NearbyFacilitiesResponse(
        origin=FacilitySearchOrigin(latitude=latitude, longitude=longitude),
        radius_km=radius_km,
        facilities=facilities,
    )
