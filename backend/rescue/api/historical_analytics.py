"""Read-only API for INDOFLOODS historical analytics."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from backend.rescue.models.historical_analytics import HistoricalAnalytics
from backend.rescue.services.historical_analytics_service import (
    HistoricalAnalyticsDataError,
    HistoricalAnalyticsService,
)


router = APIRouter()
analytics_service = HistoricalAnalyticsService()


@router.get(
    "/analytics/historical",
    response_model=HistoricalAnalytics,
    summary="Get INDOFLOODS historical analytics",
    description=(
        "Return read-only analytics derived from the INDOFLOODS v1.0 release. "
        "Event records represent gauge events, not unique disasters; mapped "
        "coordinates identify monitoring gauges, not flood extents. Provenance "
        "and additional interpretation limitations are included in the response."
    ),
    tags=["Historical Disaster Analytics"],
)
def get_historical_analytics() -> HistoricalAnalytics:
    """Return cached historical analytics from the existing service."""
    try:
        return analytics_service.get_analytics()
    except HistoricalAnalyticsDataError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Historical analytics source data is unavailable or invalid.",
        ) from exc
