"""Tests for the asynchronous Open-Meteo weather service."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from backend.rescue.services import weather_service as weather_service_module
from backend.rescue.services.weather_service import (
    FORECAST_URL,
    WeatherService,
    WeatherServiceRejectedError,
    WeatherServiceResponseError,
    WeatherServiceTimeoutError,
    WeatherServiceUnavailableError,
    _retry_delay,
)


def _provider_response() -> dict:
    return {
        "latitude": 40.75,
        "longitude": -74.0,
        "elevation": 12.0,
        "timezone": "UTC",
        "current_units": {
            "time": "iso8601",
            "interval": "seconds",
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "precipitation": "mm",
            "rain": "mm",
            "showers": "mm",
            "weather_code": "wmo code",
            "wind_speed_10m": "km/h",
            "wind_direction_10m": "°",
            "wind_gusts_10m": "km/h",
        },
        "current": {
            "time": "2026-11-09T18:00",
            "interval": 900,
            "temperature_2m": 14.2,
            "relative_humidity_2m": 64,
            "precipitation": 0.0,
            "rain": 0.0,
            "showers": 0.0,
            "weather_code": 2,
            "wind_speed_10m": 8.3,
            "wind_direction_10m": 210,
            "wind_gusts_10m": 12.1,
        },
        "hourly_units": {
            "time": "iso8601",
            "temperature_2m": "°C",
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
        "hourly": {
            "time": ["2026-11-09T18:00", "2026-11-09T19:00"],
            "temperature_2m": [14.2, 13.8],
            "relative_humidity_2m": [64, 66],
            "precipitation_probability": [5, 10],
            "precipitation": [0.0, 0.1],
            "rain": [0.0, 0.1],
            "showers": [0.0, 0.0],
            "weather_code": [2, 3],
            "wind_speed_10m": [8.3, 7.9],
            "wind_direction_10m": [210, 215],
            "wind_gusts_10m": [12.1, 11.4],
        },
        "daily_units": {
            "time": "iso8601",
            "weather_code": "wmo code",
            "temperature_2m_max": "°C",
            "temperature_2m_min": "°C",
            "precipitation_sum": "mm",
            "rain_sum": "mm",
            "showers_sum": "mm",
            "precipitation_probability_max": "%",
            "wind_speed_10m_max": "km/h",
            "wind_gusts_10m_max": "km/h",
        },
        "daily": {
            "time": ["2026-11-09", "2026-11-10"],
            "weather_code": [2, 3],
            "temperature_2m_max": [16.0, 15.0],
            "temperature_2m_min": [10.0, 9.0],
            "precipitation_sum": [0.1, 1.2],
            "rain_sum": [0.1, 1.2],
            "showers_sum": [0.0, 0.0],
            "precipitation_probability_max": [10, 30],
            "wind_speed_10m_max": [12.0, 15.0],
            "wind_gusts_10m_max": [18.0, 22.0],
        },
    }


def _mock_transport(monkeypatch, handler):
    original_client = httpx.AsyncClient
    requests = []
    timeouts = []
    transport = httpx.MockTransport(
        lambda request: (requests.append(request), handler(request))[1]
    )

    def create_client(*, timeout):
        timeouts.append(timeout)
        return original_client(transport=transport, timeout=timeout)

    monkeypatch.setattr(weather_service_module.httpx, "AsyncClient", create_client)
    return requests, timeouts


def test_weather_service_requests_explicit_units_and_validates_response(monkeypatch):
    _requests, timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_provider_response())
    )
    service = WeatherService(cache_ttl_seconds=0, forecast_days=4)

    result = asyncio.run(service.get_forecast(40.7128, -74.006))

    assert result.provider == "Open-Meteo"
    assert result.data_product == "forecast"
    assert result.requested_coordinates.latitude == 40.7128
    assert result.resolved_coordinates.latitude == 40.75
    assert result.resolved_coordinates.elevation_m == 12
    assert result.forecast_issued_at is None
    assert result.retrieved_at.tzinfo == timezone.utc
    assert result.current_conditions.valid_time == datetime(
        2026, 11, 9, 18, tzinfo=timezone.utc
    )
    assert result.hourly[0].valid_time == datetime(
        2026, 11, 9, 18, tzinfo=timezone.utc
    )
    assert len(result.hourly) == 2
    assert len(result.daily) == 2
    assert result.units.hourly["precipitation"] == "mm"
    assert timeouts[0].connect == 5
    assert timeouts[0].read == 15
    assert timeouts[0].write == 10
    assert timeouts[0].pool == 5


def test_weather_service_accepts_gmt_timezone_as_utc(monkeypatch):
    body = _provider_response()
    body["timezone"] = "GMT"
    _mock_transport(monkeypatch, lambda _request: httpx.Response(200, json=body))

    result = asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))

    assert result.current_conditions.valid_time == datetime(
        2026, 11, 9, 18, tzinfo=timezone.utc
    )
    assert result.hourly[0].valid_time == datetime(
        2026, 11, 9, 18, tzinfo=timezone.utc
    )
    assert result.daily[0].valid_time == datetime(
        2026, 11, 9, tzinfo=timezone.utc
    )


def test_weather_service_rejects_unsupported_provider_timezone(monkeypatch):
    body = _provider_response()
    body["timezone"] = "Europe/Paris"
    _mock_transport(monkeypatch, lambda _request: httpx.Response(200, json=body))

    with pytest.raises(WeatherServiceResponseError, match="invalid forecast data"):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


def test_weather_service_sends_utc_and_bounded_forecast_params(monkeypatch):
    requests, _timeouts = _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, json=_provider_response())
    )

    asyncio.run(WeatherService(cache_ttl_seconds=0, forecast_days=4).get_forecast(1, 2))

    assert str(requests[0].url).startswith(FORECAST_URL)
    assert requests[0].url.params["timezone"] == "UTC"
    assert requests[0].url.params["temperature_unit"] == "celsius"
    assert requests[0].url.params["precipitation_unit"] == "mm"
    assert requests[0].url.params["wind_speed_unit"] == "kmh"
    assert requests[0].url.params["forecast_days"] == "4"
    assert "current" in requests[0].url.params
    assert "hourly" in requests[0].url.params
    assert "daily" in requests[0].url.params


def test_weather_service_preserves_retrieval_time_and_reports_cache_age(monkeypatch):
    calls = 0

    def handle(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_provider_response())

    _mock_transport(monkeypatch, handle)
    service = WeatherService(cache_ttl_seconds=60)

    first = asyncio.run(service.get_forecast(10.0, 20.0))
    second = asyncio.run(service.get_forecast(10.0, 20.0))

    assert calls == 1
    assert second.retrieved_at == first.retrieved_at
    assert second.cache_age_seconds >= 0


def test_weather_service_refetches_after_cache_expiration(monkeypatch):
    calls = 0
    clock = [100.0]
    monkeypatch.setattr(weather_service_module.time, "monotonic", lambda: clock[0])

    def handle(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_provider_response())

    _mock_transport(monkeypatch, handle)
    service = WeatherService(cache_ttl_seconds=10)

    asyncio.run(service.get_forecast(10.0, 20.0))
    clock[0] = 105.0
    cached = asyncio.run(service.get_forecast(10.0, 20.0))
    clock[0] = 111.0
    refreshed = asyncio.run(service.get_forecast(10.0, 20.0))

    assert calls == 2
    assert cached.cache_age_seconds == 5.0
    assert refreshed.cache_age_seconds == 0.0


@pytest.mark.parametrize(
    "mutate",
    [
        lambda body: body["hourly"]["temperature_2m"].pop(),
        lambda body: body["daily"]["precipitation_sum"].pop(),
    ],
)
def test_weather_service_rejects_mismatched_time_arrays(monkeypatch, mutate):
    body = _provider_response()
    mutate(body)
    _mock_transport(monkeypatch, lambda _request: httpx.Response(200, json=body))

    with pytest.raises(WeatherServiceResponseError, match="invalid forecast data"):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


def test_weather_service_rejects_non_finite_provider_values(monkeypatch):
    body = _provider_response()
    body["hourly"]["temperature_2m"][0] = float("nan")
    encoded_body = json.dumps(body, allow_nan=True).encode("utf-8")
    _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, content=encoded_body)
    )

    with pytest.raises(WeatherServiceResponseError):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda body: body["hourly_units"].update(temperature_2m="°F"),
        lambda body: body["current"].pop("temperature_2m"),
    ],
)
def test_weather_service_rejects_missing_fields_and_invalid_units(monkeypatch, mutate):
    body = _provider_response()
    mutate(body)
    _mock_transport(monkeypatch, lambda _request: httpx.Response(200, json=body))

    with pytest.raises(WeatherServiceResponseError):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


@pytest.mark.parametrize(
    ("section", "timestamp"),
    [
        ("current", "2026-11-09"),
        ("hourly", "2026-11-09"),
        ("current", "2026-02-30T18:00"),
        ("hourly", "2026-02-30T18:00"),
        ("current", "not-a-timestamp"),
        ("hourly", "not-a-timestamp"),
    ],
)
def test_weather_service_rejects_invalid_current_and_hourly_timestamps(
    monkeypatch, section, timestamp
):
    body = _provider_response()
    if section == "current":
        body["current"]["time"] = timestamp
    else:
        body["hourly"]["time"][0] = timestamp
    _mock_transport(monkeypatch, lambda _request: httpx.Response(200, json=body))

    with pytest.raises(WeatherServiceResponseError):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


def test_weather_service_rejects_invalid_json(monkeypatch):
    _mock_transport(
        monkeypatch, lambda _request: httpx.Response(200, content=b"{invalid")
    )

    with pytest.raises(WeatherServiceResponseError, match="invalid JSON"):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))


def test_weather_service_timeout_is_reported_without_provider_details(monkeypatch):
    def handle(request):
        raise httpx.ReadTimeout("private provider details", request=request)

    _mock_transport(monkeypatch, handle)

    with pytest.raises(WeatherServiceTimeoutError, match="timed out") as error:
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))
    assert "private" not in str(error.value)


def test_weather_service_retries_connection_failures(monkeypatch):
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ConnectError("private connection details", request=request)
        return httpx.Response(200, json=_provider_response())

    _mock_transport(monkeypatch, handle)
    result = asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))

    assert result.provider == "Open-Meteo"
    assert calls == 3


@pytest.mark.parametrize("status_code", [429, 503])
def test_weather_service_retries_rate_limit_and_server_errors(monkeypatch, status_code):
    calls = 0

    def handle(_request):
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(status_code, headers={"Retry-After": "0"})
        return httpx.Response(200, json=_provider_response())

    _mock_transport(monkeypatch, handle)
    asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))

    assert calls == 3


def test_weather_service_waits_numeric_retry_after(monkeypatch):
    calls = 0
    delays = []

    async def record_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(weather_service_module.asyncio, "sleep", record_sleep)

    def handle(_request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, headers={"Retry-After": "1.5"})
        return httpx.Response(200, json=_provider_response())

    _mock_transport(monkeypatch, handle)
    asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))

    assert calls == 2
    assert delays == [1.5]


def test_weather_service_parses_http_date_retry_after():
    now = datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc)
    retry_at = now + timedelta(seconds=2)

    assert _retry_delay(0, format_datetime(retry_at), now=now) == 2.0


def test_weather_service_stops_when_retry_after_exceeds_budget(monkeypatch):
    calls = 0

    def handle(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "3"})

    _mock_transport(monkeypatch, handle)

    with pytest.raises(WeatherServiceUnavailableError, match="beyond the configured limit"):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))

    assert calls == 1


def test_weather_service_does_not_retry_permanent_client_errors(monkeypatch):
    calls = 0

    def handle(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(404, text="private provider details")

    _mock_transport(monkeypatch, handle)

    with pytest.raises(WeatherServiceRejectedError, match="rejected"):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))
    assert calls == 1


def test_weather_service_reports_exhausted_retries_as_unavailable(monkeypatch):
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("private connection details", request=request)

    _mock_transport(monkeypatch, handle)

    with pytest.raises(WeatherServiceUnavailableError):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))
    assert calls == 3


@pytest.mark.parametrize("status_code", [429, 500, 503])
def test_weather_service_reports_exhausted_upstream_retries(
    monkeypatch, status_code
):
    calls = 0

    def handle(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, headers={"Retry-After": "0"})

    _mock_transport(monkeypatch, handle)

    with pytest.raises(WeatherServiceUnavailableError):
        asyncio.run(WeatherService(cache_ttl_seconds=0).get_forecast(1, 2))
    assert calls == 3
