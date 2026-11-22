"""API tests for weather input validation and upstream error mapping."""

import pytest
from fastapi.testclient import TestClient

from backend.rescue.api import weather
from backend.rescue.main import app
from backend.rescue.models.weather import WeatherForecastResponse
from backend.rescue.services.weather_conditions_service import (
    WeatherConditionsInputError,
)
from backend.rescue.services.weather_service import (
    WeatherServiceRejectedError,
    WeatherServiceResponseError,
    WeatherServiceTimeoutError,
    WeatherServiceUnavailableError,
)

client = TestClient(app)


def _valid_response(
    *, forecast_issued_at: str | None = None
) -> WeatherForecastResponse:
    return WeatherForecastResponse(
        provider="Open-Meteo",
        data_product="forecast",
        requested_coordinates={"latitude": 10, "longitude": 20},
        resolved_coordinates={"latitude": 10.1, "longitude": 20.1, "elevation_m": 5},
        retrieved_at="2026-11-09T18:00:00Z",
        forecast_issued_at=forecast_issued_at,
        cache_age_seconds=0,
        units={
            "current": {
                "temperature_2m": "°C",
                "precipitation": "mm",
                "rain": "mm",
                "showers": "mm",
                "wind_speed_10m": "km/h",
                "wind_gusts_10m": "km/h",
            },
            "hourly": {
                "precipitation_probability": "%",
                "precipitation": "mm",
                "rain": "mm",
                "showers": "mm",
            },
            "daily": {
                "precipitation_probability_max": "%",
                "precipitation_sum": "mm",
                "rain_sum": "mm",
                "showers_sum": "mm",
                "wind_speed_10m_max": "km/h",
                "wind_gusts_10m_max": "km/h",
                "temperature_2m_min": "°C",
                "temperature_2m_max": "°C",
            },
        },
        current_conditions={
            "valid_time": "2026-11-09T18:00:00Z",
            "temperature_2m": 10,
            "relative_humidity_2m": 50,
            "precipitation": 0,
            "rain": 0,
            "showers": 0,
            "weather_code": 1,
            "wind_speed_10m": 5,
            "wind_direction_10m": 180,
            "wind_gusts_10m": 8,
        },
        hourly=[
            {
                "valid_time": "2026-11-09T19:00:00Z",
                "temperature_2m": 9,
                "relative_humidity_2m": 55,
                "precipitation_probability": 35,
                "precipitation": 0.4,
                "rain": 0.3,
                "showers": 0.1,
                "weather_code": 61,
                "wind_speed_10m": 7,
                "wind_direction_10m": 190,
                "wind_gusts_10m": 11,
            }
        ],
        daily=[
            {
                "valid_time": "2026-11-10T00:00:00Z",
                "weather_code": 61,
                "temperature_2m_max": 12,
                "temperature_2m_min": 3,
                "precipitation_sum": 1.2,
                "rain_sum": 1.1,
                "showers_sum": 0.1,
                "precipitation_probability_max": 55,
                "wind_speed_10m_max": 15,
                "wind_gusts_10m_max": 22,
            }
        ],
    )


def test_weather_api_returns_forecast(monkeypatch):
    async def return_forecast(latitude, longitude):
        assert latitude == 10
        assert longitude == 20
        return _valid_response()

    monkeypatch.setattr(weather.weather_service, "get_forecast", return_forecast)

    response = client.get("/weather?latitude=10&longitude=20")

    assert response.status_code == 200
    assert response.json()["provider"] == "Open-Meteo"
    assert response.json()["forecast_issued_at"] is None
    assert response.json()["requested_coordinates"] == {
        "latitude": 10,
        "longitude": 20,
        "elevation_m": None,
    }


def test_weather_conditions_api_returns_assessment_from_existing_services(monkeypatch):
    forecast = _valid_response(
        forecast_issued_at="2026-11-09T17:30:00Z"
    )
    fetch_calls = []
    assessment_inputs = []
    original_assess = weather.weather_conditions_service.assess

    async def return_forecast(latitude, longitude):
        fetch_calls.append((latitude, longitude))
        return forecast

    def assess(forecast_input):
        assessment_inputs.append(forecast_input)
        return original_assess(forecast_input)

    monkeypatch.setattr(weather.weather_service, "get_forecast", return_forecast)
    monkeypatch.setattr(weather.weather_conditions_service, "assess", assess)

    response = client.get("/weather/conditions?latitude=10&longitude=20")

    assert response.status_code == 200
    assert fetch_calls == [(10, 20)]
    assert assessment_inputs == [forecast]
    assert assessment_inputs[0] is forecast

    body = response.json()
    assert body["provider"] == "Open-Meteo"
    assert body["data_product"] == "forecast"
    assert body["retrieved_at"] == "2026-11-09T18:00:00Z"
    assert body["forecast_issued_at"] == "2026-11-09T17:30:00Z"
    assert body["limitations"] == [
        "Weather data is model-derived, not a local instrument observation.",
        "Weather conditions alone do not establish flood danger.",
        "No flood warning, emergency alert, or mission dispatch is generated.",
    ]

    current_temperature = next(
        item
        for item in body["current_conditions"]
        if item["field"] == "temperature_2m"
    )
    assert current_temperature == {
        "label": "Provider-reported current conditions",
        "period": "current",
        "field": "temperature_2m",
        "value": 10.0,
        "unit": "°C",
        "availability": "available",
        "valid_time": "2026-11-09T18:00:00Z",
        "retrieved_at": "2026-11-09T18:00:00Z",
        "provider": "Open-Meteo",
        "data_product": "forecast",
    }
    assert current_temperature["unit"] == "°C"

    hourly_precipitation = next(
        item
        for item in body["hourly_forecast"]
        if item["field"] == "precipitation_probability"
    )
    assert hourly_precipitation["value"] == 35.0
    assert hourly_precipitation["unit"] == "%"
    assert hourly_precipitation["period"] == "hourly_forecast"
    assert hourly_precipitation["valid_time"] == "2026-11-09T19:00:00Z"

    daily_wind = next(
        item
        for item in body["daily_forecast"]
        if item["field"] == "wind_speed_10m_max"
    )
    assert daily_wind["value"] == 15.0
    assert daily_wind["unit"] == "km/h"
    assert daily_wind["period"] == "daily_forecast"
    assert daily_wind["valid_time"] == "2026-11-10T00:00:00Z"

    daily_max_temperature = next(
        item
        for item in body["daily_forecast"]
        if item["field"] == "temperature_2m_max"
    )
    daily_min_temperature = next(
        item
        for item in body["daily_forecast"]
        if item["field"] == "temperature_2m_min"
    )
    assert daily_max_temperature["unit"] == "°C"
    assert daily_min_temperature["unit"] == "°C"

    forbidden_fields = {
        "risk_score",
        "risk_level",
        "warning_level",
        "alert",
        "dispatch",
    }

    def response_field_names(value):
        if isinstance(value, dict):
            for key, nested in value.items():
                yield key
                yield from response_field_names(nested)
        elif isinstance(value, list):
            for nested in value:
                yield from response_field_names(nested)

    assert forbidden_fields.isdisjoint(response_field_names(body))


def test_weather_and_conditions_routes_coexist_with_distinct_response_models(
    monkeypatch,
):
    async def return_forecast(_latitude, _longitude):
        return _valid_response()

    monkeypatch.setattr(weather.weather_service, "get_forecast", return_forecast)

    forecast_response = client.get("/weather?latitude=10&longitude=20")
    conditions_response = client.get("/weather/conditions?latitude=10&longitude=20")

    assert forecast_response.status_code == 200
    assert "requested_coordinates" in forecast_response.json()
    assert "current_conditions" in forecast_response.json()
    assert "limitations" not in forecast_response.json()

    assert conditions_response.status_code == 200
    assert "requested_coordinates" not in conditions_response.json()
    assert "current_conditions" in conditions_response.json()
    assert "hourly_forecast" in conditions_response.json()
    assert "daily_forecast" in conditions_response.json()
    assert "limitations" in conditions_response.json()


@pytest.mark.parametrize(
    "query",
    [
        "?latitude=90.1&longitude=20",
        "?latitude=-90.1&longitude=20",
        "?latitude=10&longitude=180.1",
        "?latitude=10&longitude=-180.1",
        "?latitude=nan&longitude=20",
        "?latitude=10&longitude=inf",
        "?latitude=10",
    ],
)
def test_weather_api_rejects_invalid_coordinates(query):
    response = client.get(f"/weather{query}")

    assert response.status_code == 422


@pytest.mark.parametrize(
    "query",
    [
        "?latitude=90.1&longitude=20",
        "?latitude=-90.1&longitude=20",
        "?latitude=10&longitude=180.1",
        "?latitude=10&longitude=-180.1",
        "?latitude=nan&longitude=20",
        "?latitude=10&longitude=inf",
        "?latitude=10",
    ],
)
def test_weather_conditions_api_rejects_invalid_coordinates(query):
    response = client.get(f"/weather/conditions{query}")

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("service_error", "status_code", "detail"),
    [
        (WeatherServiceTimeoutError, 504, "Weather provider timed out."),
        (
            WeatherServiceUnavailableError,
            503,
            "Weather provider is unavailable.",
        ),
        (
            WeatherServiceResponseError,
            502,
            "Weather provider returned an invalid response.",
        ),
        (
            WeatherServiceRejectedError,
            502,
            "Weather provider rejected the request.",
        ),
    ],
)
def test_weather_api_maps_upstream_errors_safely(
    monkeypatch, service_error, status_code, detail
):
    async def raise_error(_latitude, _longitude):
        raise service_error("private upstream details")

    monkeypatch.setattr(weather.weather_service, "get_forecast", raise_error)

    response = client.get("/weather?latitude=10&longitude=20")

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
    assert "private" not in response.text


@pytest.mark.parametrize(
    ("service_error", "status_code", "detail"),
    [
        (WeatherServiceTimeoutError, 504, "Weather provider timed out."),
        (
            WeatherServiceUnavailableError,
            503,
            "Weather provider is unavailable.",
        ),
        (
            WeatherServiceResponseError,
            502,
            "Weather provider returned an invalid response.",
        ),
        (
            WeatherServiceRejectedError,
            502,
            "Weather provider rejected the request.",
        ),
    ],
)
def test_weather_conditions_api_maps_upstream_errors_safely(
    monkeypatch, service_error, status_code, detail
):
    async def raise_error(_latitude, _longitude):
        raise service_error("private upstream details")

    monkeypatch.setattr(weather.weather_service, "get_forecast", raise_error)

    response = client.get("/weather/conditions?latitude=10&longitude=20")

    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
    assert "private" not in response.text


def test_weather_conditions_api_maps_assessment_input_error_safely(monkeypatch):
    async def return_forecast(_latitude, _longitude):
        return _valid_response()

    def raise_error(_forecast):
        raise WeatherConditionsInputError("private assessment details")

    monkeypatch.setattr(weather.weather_service, "get_forecast", return_forecast)
    monkeypatch.setattr(weather.weather_conditions_service, "assess", raise_error)

    response = client.get("/weather/conditions?latitude=10&longitude=20")

    assert response.status_code == 502
    assert response.json() == {"detail": "Weather conditions could not be assessed."}
    assert "private" not in response.text
