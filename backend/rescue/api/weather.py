"""Open-Meteo-backed weather forecast endpoint."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from backend.rescue.models.weather import WeatherForecastResponse
from backend.rescue.models.weather_conditions import WeatherConditionsAssessment
from backend.rescue.services.weather_service import (
    WeatherService,
    WeatherServiceRejectedError,
    WeatherServiceResponseError,
    WeatherServiceTimeoutError,
    WeatherServiceUnavailableError,
)
from backend.rescue.services.weather_conditions_service import (
    WeatherConditionsInputError,
    WeatherConditionsService,
)

router = APIRouter()
weather_service = WeatherService()
weather_conditions_service = WeatherConditionsService()


@router.get(
    "/weather",
    response_model=WeatherForecastResponse,
    summary="Get current conditions and forecast",
    description=(
        "Return UTC current conditions and bounded hourly and daily forecasts "
        "from Open-Meteo. This endpoint does not issue weather warnings."
    ),
    tags=["Weather Intelligence"],
)
async def get_weather(
    latitude: Annotated[
        float, Query(ge=-90.0, le=90.0, allow_inf_nan=False)
    ],
    longitude: Annotated[
        float, Query(ge=-180.0, le=180.0, allow_inf_nan=False)
    ],
) -> WeatherForecastResponse:
    """Fetch weather for explicitly supplied geographic coordinates."""
    try:
        return await weather_service.get_forecast(latitude, longitude)
    except WeatherServiceTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Weather provider timed out.",
        ) from exc
    except WeatherServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Weather provider is unavailable.",
        ) from exc
    except WeatherServiceResponseError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Weather provider returned an invalid response.",
        ) from exc
    except WeatherServiceRejectedError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Weather provider rejected the request.",
        ) from exc


@router.get(
    "/weather/conditions",
    response_model=WeatherConditionsAssessment,
    summary="Assess descriptive weather conditions",
    description=(
        "Return descriptive labels from validated Open-Meteo data. "
        "This endpoint does not issue weather warnings."
    ),
    tags=["Weather Intelligence"],
)
async def get_weather_conditions(
    latitude: Annotated[
        float, Query(ge=-90.0, le=90.0, allow_inf_nan=False)
    ],
    longitude: Annotated[
        float, Query(ge=-180.0, le=180.0, allow_inf_nan=False)
    ],
) -> WeatherConditionsAssessment:
    """Fetch validated weather data and return its descriptive assessment."""
    try:
        forecast = await weather_service.get_forecast(latitude, longitude)
        return weather_conditions_service.assess(forecast)
    except WeatherConditionsInputError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Weather conditions could not be assessed.",
        ) from exc
    except WeatherServiceTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Weather provider timed out.",
        ) from exc
    except WeatherServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Weather provider is unavailable.",
        ) from exc
    except WeatherServiceResponseError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Weather provider returned an invalid response.",
        ) from exc
    except WeatherServiceRejectedError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Weather provider rejected the request.",
        ) from exc
