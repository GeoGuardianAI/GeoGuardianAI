"""Asynchronous Open-Meteo forecast client and response validation."""

from __future__ import annotations

import asyncio
import math
import os
import time
from collections import OrderedDict
from datetime import date, datetime, time as datetime_time, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from backend.rescue.models.weather import (
    CurrentWeather,
    DailyWeather,
    HourlyWeather,
    WeatherCoordinates,
    WeatherForecastResponse,
    WeatherUnits,
)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT = httpx.Timeout(connect=5.0, read=15.0, write=10.0, pool=5.0)
MAX_ATTEMPTS = 3
MAX_RETRY_DELAY_SECONDS = 2.0
MAX_CACHE_ENTRIES = 256
DEFAULT_CACHE_TTL_SECONDS = 300.0
DEFAULT_FORECAST_DAYS = 7

CURRENT_FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "rain",
    "showers",
    "weather_code",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
)
HOURLY_FIELDS = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation_probability",
    "precipitation",
    "rain",
    "showers",
    "weather_code",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
)
DAILY_FIELDS = (
    "weather_code",
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "rain_sum",
    "showers_sum",
    "precipitation_probability_max",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
)
EXPECTED_UNITS = {
    "current": {
        "temperature_2m": "\u00b0C",
        "relative_humidity_2m": "%",
        "precipitation": "mm",
        "rain": "mm",
        "showers": "mm",
        "weather_code": "wmo code",
        "wind_speed_10m": "km/h",
        "wind_direction_10m": "°",
        "wind_gusts_10m": "km/h",
    },
    "hourly": {
        "temperature_2m": "\u00b0C",
        "relative_humidity_2m": "%",
        "precipitation_probability": "%",
        "precipitation": "mm",
        "rain": "mm",
        "showers": "mm",
        "weather_code": "wmo code",
        "wind_speed_10m": "km/h",
        "wind_direction_10m": "°",
        "wind_gusts_10m": "km/h",
    },
    "daily": {
        "weather_code": "wmo code",
        "temperature_2m_max": "\u00b0C",
        "temperature_2m_min": "\u00b0C",
        "precipitation_sum": "mm",
        "rain_sum": "mm",
        "showers_sum": "mm",
        "precipitation_probability_max": "%",
        "wind_speed_10m_max": "km/h",
        "wind_gusts_10m_max": "km/h",
    },
}


class WeatherServiceError(Exception):
    """Base type for safe, client-facing weather-provider failures."""


class WeatherServiceUnavailableError(WeatherServiceError):
    """The provider could not be reached or rejected the request."""


class WeatherServiceTimeoutError(WeatherServiceError):
    """The provider did not respond within the configured timeout."""


class WeatherServiceResponseError(WeatherServiceError):
    """The provider returned malformed or invalid forecast data."""


class WeatherServiceRejectedError(WeatherServiceError):
    """The provider rejected the request with a permanent client error."""


class WeatherService:
    """Fetch and briefly cache validated Open-Meteo forecast data."""

    def __init__(
        self,
        *,
        cache_ttl_seconds: float | None = None,
        forecast_days: int | None = None,
    ) -> None:
        self.cache_ttl_seconds = (
            _read_cache_ttl()
            if cache_ttl_seconds is None
            else _validate_cache_ttl(cache_ttl_seconds)
        )
        self.forecast_days = (
            _read_forecast_days()
            if forecast_days is None
            else _validate_forecast_days(forecast_days)
        )
        self._cache: OrderedDict[
            tuple[float, float],
            tuple[float, WeatherForecastResponse],
        ] = OrderedDict()

    async def get_forecast(
        self, latitude: float, longitude: float
    ) -> WeatherForecastResponse:
        """Return a forecast for the exact requested coordinates."""
        key = (latitude, longitude)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None:
            cached_at, cached_response = cached
            age = now - cached_at
            if age < self.cache_ttl_seconds:
                self._cache.move_to_end(key)
                return cached_response.model_copy(
                    update={"cache_age_seconds": age}
                )
            del self._cache[key]

        payload = {
            "latitude": latitude,
            "longitude": longitude,
            "current": ",".join(CURRENT_FIELDS),
            "hourly": ",".join(HOURLY_FIELDS),
            "daily": ",".join(DAILY_FIELDS),
            "forecast_days": self.forecast_days,
            "timezone": "UTC",
            "temperature_unit": "celsius",
            "precipitation_unit": "mm",
            "wind_speed_unit": "kmh",
        }
        data, retrieved_at = await self._request_forecast(payload)
        result = _parse_provider_response(
            data=data,
            requested_latitude=latitude,
            requested_longitude=longitude,
            retrieved_at=retrieved_at,
            forecast_days=self.forecast_days,
        )

        if self.cache_ttl_seconds > 0:
            self._cache[key] = (time.monotonic(), result)
            self._cache.move_to_end(key)
            while len(self._cache) > MAX_CACHE_ENTRIES:
                self._cache.popitem(last=False)

        return result

    async def _request_forecast(
        self, params: dict[str, Any]
    ) -> tuple[dict[str, Any], datetime]:
        for attempt in range(MAX_ATTEMPTS):
            try:
                async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                    response = await client.get(FORECAST_URL, params=params)
            except httpx.TimeoutException as exc:
                raise WeatherServiceTimeoutError(
                    "Weather provider request timed out."
                ) from exc
            except httpx.NetworkError as exc:
                if attempt + 1 == MAX_ATTEMPTS:
                    raise WeatherServiceUnavailableError(
                        "Weather provider is unavailable."
                    ) from exc
                await asyncio.sleep(_retry_delay(attempt))
                continue
            except httpx.RequestError as exc:
                raise WeatherServiceUnavailableError(
                    "Weather provider request failed."
                ) from exc

            if response.status_code == 429 or 500 <= response.status_code <= 599:
                if attempt + 1 < MAX_ATTEMPTS:
                    retry_delay = _retry_delay(
                        attempt, response.headers.get("Retry-After")
                    )
                    if retry_delay is None:
                        raise WeatherServiceUnavailableError(
                            "Weather provider requested a retry delay beyond the configured limit."
                        )
                    await asyncio.sleep(retry_delay)
                    continue
                raise WeatherServiceUnavailableError(
                    "Weather provider is temporarily unavailable."
                )
            if not 200 <= response.status_code < 300:
                raise WeatherServiceRejectedError(
                    "Weather provider rejected the request."
                )

            retrieved_at = datetime.now(timezone.utc)
            try:
                data = response.json()
            except (ValueError, UnicodeDecodeError) as exc:
                raise WeatherServiceResponseError(
                    "Weather provider returned invalid JSON."
                ) from exc
            if not isinstance(data, dict):
                raise WeatherServiceResponseError(
                    "Weather provider returned an invalid response."
                )
            return data, retrieved_at

        raise WeatherServiceUnavailableError("Weather provider is unavailable.")


def _read_cache_ttl() -> float:
    raw_value = os.environ.get(
        "GEOGUARDIAN_WEATHER_CACHE_TTL_SECONDS",
        str(DEFAULT_CACHE_TTL_SECONDS),
    )
    try:
        value = float(raw_value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("GEOGUARDIAN_WEATHER_CACHE_TTL_SECONDS must be numeric.") from exc
    return _validate_cache_ttl(value)


def _validate_cache_ttl(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Weather cache TTL must be a nonnegative finite number.")
    if not math.isfinite(value) or value < 0:
        raise ValueError("Weather cache TTL must be a nonnegative finite number.")
    return float(value)


def _read_forecast_days() -> int:
    raw_value = os.environ.get(
        "GEOGUARDIAN_WEATHER_FORECAST_DAYS",
        str(DEFAULT_FORECAST_DAYS),
    )
    try:
        value = int(raw_value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("GEOGUARDIAN_WEATHER_FORECAST_DAYS must be an integer.") from exc
    return _validate_forecast_days(value)


def _validate_forecast_days(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 16:
        raise ValueError("Weather forecast days must be an integer from 1 to 16.")
    return value


def _retry_delay(
    attempt: int,
    retry_after: str | None = None,
    *,
    now: datetime | None = None,
) -> float | None:
    if retry_after is not None:
        try:
            delay = float(retry_after)
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(retry_after)
            except (TypeError, ValueError, OverflowError):
                retry_at = None
            if retry_at is None:
                delay = min(MAX_RETRY_DELAY_SECONDS, 0.1 * (2**attempt))
            else:
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                current_time = now or datetime.now(timezone.utc)
                delay = (retry_at - current_time).total_seconds()
        if not math.isfinite(delay):
            delay = MAX_RETRY_DELAY_SECONDS + 1
        if delay > MAX_RETRY_DELAY_SECONDS:
            return None
        return max(0.0, delay)
    return min(MAX_RETRY_DELAY_SECONDS, 0.1 * (2**attempt))


def _finite_number(value: Any, *, name: str, allow_none: bool = True) -> float | None:
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be a finite number.")
    return result


def _weather_code(value: Any, *, name: str) -> int | None:
    if value is None:
        return None
    numeric = _finite_number(value, name=name, allow_none=False)
    if numeric is None:
        raise ValueError(f"{name} must be an integer.")
    if not numeric.is_integer():
        raise ValueError(f"{name} must be an integer.")
    return int(numeric)


def _utc_datetime(value: Any, *, name: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be an ISO timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO timestamp.") from exc
    if "T" not in value and " " not in value:
        raise ValueError(f"{name} must include a time.")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{name} must be in UTC.")
    return parsed.astimezone(timezone.utc)


def _provider_units(data: dict[str, Any]) -> WeatherUnits:
    raw_units: dict[str, dict[str, str]] = {}
    for section in ("current", "hourly", "daily"):
        units = data.get(f"{section}_units")
        if not isinstance(units, dict):
            raise ValueError(f"{section}_units must be an object.")
        expected = EXPECTED_UNITS[section]
        for field, expected_unit in expected.items():
            if units.get(field) != expected_unit:
                raise ValueError(f"{section} unit for {field} is invalid.")
        raw_units[section] = {
            field: units[field]
            for field in expected
        }
    return WeatherUnits(**raw_units)


def _required_value(payload: dict[str, Any], field: str, section: str) -> Any:
    if field not in payload:
        raise ValueError(f"{section}.{field} is missing")
    return payload[field]


def _parse_provider_response(
    *,
    data: dict[str, Any],
    requested_latitude: float,
    requested_longitude: float,
    retrieved_at: datetime,
    forecast_days: int,
) -> WeatherForecastResponse:
    try:
        if data.get("error") is True:
            raise ValueError("provider reported an error")
        if data.get("timezone") not in {"UTC", "GMT"}:
            raise ValueError("provider timezone is not UTC")

        latitude = _finite_number(data.get("latitude"), name="latitude", allow_none=False)
        longitude = _finite_number(data.get("longitude"), name="longitude", allow_none=False)
        elevation = _finite_number(data.get("elevation"), name="elevation")
        if latitude is None or longitude is None:
            raise ValueError("provider coordinates are missing")

        current = data.get("current")
        if not isinstance(current, dict):
            raise ValueError("current must be an object")
        current_values: dict[str, Any] = {
            "valid_time": _utc_datetime(
                _required_value(current, "time", "current"), name="current.time"
            ),
        }
        for field in CURRENT_FIELDS:
            value = _required_value(current, field, "current")
            if field == "weather_code":
                current_values[field] = _weather_code(
                    value, name=f"current.{field}"
                )
            else:
                current_values[field] = _finite_number(
                    value, name=f"current.{field}"
                )
        current_result = CurrentWeather(**current_values)

        hourly = data.get("hourly")
        if not isinstance(hourly, dict) or not isinstance(hourly.get("time"), list):
            raise ValueError("hourly time must be an array")
        hourly_times = hourly["time"]
        if not hourly_times:
            raise ValueError("hourly time must not be empty")
        for field in HOURLY_FIELDS:
            if not isinstance(hourly.get(field), list) or len(hourly[field]) != len(hourly_times):
                raise ValueError(f"hourly arrays for {field} have mismatched lengths")
        if len(hourly_times) > forecast_days * 24 + 1:
            raise ValueError("hourly forecast exceeds the configured horizon")
        hourly_results: list[HourlyWeather] = []
        for index, valid_time in enumerate(hourly_times):
            record: dict[str, Any] = {
                "valid_time": _utc_datetime(
                    valid_time, name=f"hourly.time[{index}]"
                )
            }
            for field in HOURLY_FIELDS:
                value = hourly[field][index]
                record[field] = (
                    _weather_code(value, name=f"hourly.{field}[{index}]")
                    if field == "weather_code"
                    else _finite_number(value, name=f"hourly.{field}[{index}]")
                )
            hourly_results.append(HourlyWeather(**record))

        daily = data.get("daily")
        if not isinstance(daily, dict) or not isinstance(daily.get("time"), list):
            raise ValueError("daily time must be an array")
        daily_times = daily["time"]
        if not daily_times:
            raise ValueError("daily time must not be empty")
        for field in DAILY_FIELDS:
            if not isinstance(daily.get(field), list) or len(daily[field]) != len(daily_times):
                raise ValueError(f"daily arrays for {field} have mismatched lengths")
        if len(daily_times) > forecast_days:
            raise ValueError("daily forecast exceeds the configured horizon")
        daily_results: list[DailyWeather] = []
        for index, valid_date in enumerate(daily_times):
            if not isinstance(valid_date, str):
                raise ValueError(f"daily.time[{index}] must be a date")
            try:
                parsed_date = date.fromisoformat(valid_date)
            except ValueError as exc:
                raise ValueError(f"daily.time[{index}] must be a date") from exc
            record = {
                "valid_time": datetime.combine(
                    parsed_date, datetime_time.min, tzinfo=timezone.utc
                )
            }
            for field in DAILY_FIELDS:
                value = daily[field][index]
                record[field] = (
                    _weather_code(value, name=f"daily.{field}[{index}]")
                    if field == "weather_code"
                    else _finite_number(value, name=f"daily.{field}[{index}]")
                )
            daily_results.append(DailyWeather(**record))

        return WeatherForecastResponse(
            provider="Open-Meteo",
            data_product="forecast",
            requested_coordinates=WeatherCoordinates(
                latitude=requested_latitude,
                longitude=requested_longitude,
            ),
            resolved_coordinates=WeatherCoordinates(
                latitude=latitude,
                longitude=longitude,
                elevation_m=elevation,
            ),
            retrieved_at=retrieved_at,
            forecast_issued_at=None,
            cache_age_seconds=0.0,
            units=_provider_units(data),
            current_conditions=current_result,
            hourly=hourly_results,
            daily=daily_results,
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise WeatherServiceResponseError(
            "Weather provider returned invalid forecast data."
        ) from exc
