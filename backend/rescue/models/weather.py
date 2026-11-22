"""Response models for provider-backed weather forecasts."""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator


class WeatherCoordinates(BaseModel):
    """Coordinates associated with the requested or resolved forecast location."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    elevation_m: float | None = Field(default=None, allow_inf_nan=False)


class CurrentWeather(BaseModel):
    """Provider's current model conditions and their valid time."""

    model_config = ConfigDict(extra="forbid")

    valid_time: datetime
    temperature_2m: float | None = Field(..., allow_inf_nan=False)
    relative_humidity_2m: float | None = Field(..., allow_inf_nan=False)
    precipitation: float | None = Field(..., allow_inf_nan=False)
    rain: float | None = Field(..., allow_inf_nan=False)
    showers: float | None = Field(..., allow_inf_nan=False)
    weather_code: int | None
    wind_speed_10m: float | None = Field(..., allow_inf_nan=False)
    wind_direction_10m: float | None = Field(..., allow_inf_nan=False)
    wind_gusts_10m: float | None = Field(..., allow_inf_nan=False)

    @field_validator("valid_time")
    @classmethod
    def valid_time_is_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timezone.utc.utcoffset(value):
            raise ValueError("valid_time must be UTC")
        return value


class HourlyWeather(BaseModel):
    """One timestamped forecast hour."""

    model_config = ConfigDict(extra="forbid")

    valid_time: datetime
    temperature_2m: float | None = Field(..., allow_inf_nan=False)
    relative_humidity_2m: float | None = Field(..., allow_inf_nan=False)
    precipitation_probability: float | None = Field(..., allow_inf_nan=False)
    precipitation: float | None = Field(..., allow_inf_nan=False)
    rain: float | None = Field(..., allow_inf_nan=False)
    showers: float | None = Field(..., allow_inf_nan=False)
    weather_code: int | None
    wind_speed_10m: float | None = Field(..., allow_inf_nan=False)
    wind_direction_10m: float | None = Field(..., allow_inf_nan=False)
    wind_gusts_10m: float | None = Field(..., allow_inf_nan=False)

    @field_validator("valid_time")
    @classmethod
    def valid_time_is_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timezone.utc.utcoffset(value):
            raise ValueError("valid_time must be UTC")
        return value


class DailyWeather(BaseModel):
    """One UTC-day forecast summary."""

    model_config = ConfigDict(extra="forbid")

    valid_time: datetime
    weather_code: int | None
    temperature_2m_max: float | None = Field(..., allow_inf_nan=False)
    temperature_2m_min: float | None = Field(..., allow_inf_nan=False)
    precipitation_sum: float | None = Field(..., allow_inf_nan=False)
    rain_sum: float | None = Field(..., allow_inf_nan=False)
    showers_sum: float | None = Field(..., allow_inf_nan=False)
    precipitation_probability_max: float | None = Field(..., allow_inf_nan=False)
    wind_speed_10m_max: float | None = Field(..., allow_inf_nan=False)
    wind_gusts_10m_max: float | None = Field(..., allow_inf_nan=False)

    @field_validator("valid_time")
    @classmethod
    def valid_time_is_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() != timezone.utc.utcoffset(value):
            raise ValueError("valid_time must be UTC")
        return value


class WeatherUnits(BaseModel):
    """Units returned by Open-Meteo for each time resolution."""

    model_config = ConfigDict(extra="forbid")

    current: dict[str, str]
    hourly: dict[str, str]
    daily: dict[str, str]


class WeatherForecastResponse(BaseModel):
    """Validated forecast data with source, location, and freshness metadata."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    data_product: str
    requested_coordinates: WeatherCoordinates
    resolved_coordinates: WeatherCoordinates
    retrieved_at: datetime
    forecast_issued_at: datetime | None = None
    cache_age_seconds: float = Field(..., ge=0.0, allow_inf_nan=False)
    units: WeatherUnits
    current_conditions: CurrentWeather
    hourly: list[HourlyWeather]
    daily: list[DailyWeather]

    @field_validator("retrieved_at", "forecast_issued_at")
    @classmethod
    def timestamps_are_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and (
            value.tzinfo is None
            or value.utcoffset() != timezone.utc.utcoffset(value)
        ):
            raise ValueError("timestamps must be UTC")
        return value
