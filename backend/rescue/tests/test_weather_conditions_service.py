"""Tests for deterministic descriptive weather-condition assessments."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from backend.rescue.models.weather import WeatherForecastResponse
from backend.rescue.services.weather_conditions_service import (
    WeatherConditionsInputError,
    WeatherConditionsService,
)


RETRIEVED_AT = datetime(2026, 11, 20, 17, 0, tzinfo=timezone.utc)
CURRENT_TIME = datetime(2026, 11, 20, 17, 0, tzinfo=timezone.utc)
HOURLY_TIME = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)
DAILY_TIME = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)


def _forecast(
    *,
    current_overrides: dict | None = None,
    hourly: list[dict] | None = None,
    daily: list[dict] | None = None,
    hourly_units: dict | None = None,
    provider: str = "Open-Meteo",
    data_product: str = "forecast",
    forecast_issued_at: datetime | None = None,
    hourly_valid_time: datetime | str = HOURLY_TIME,
    daily_valid_time: datetime | str = DAILY_TIME,
) -> WeatherForecastResponse:
    current = {
        "valid_time": CURRENT_TIME,
        "temperature_2m": 14.2,
        "relative_humidity_2m": 64,
        "precipitation": 0.1,
        "rain": 0.1,
        "showers": 0.0,
        "weather_code": 2,
        "wind_speed_10m": 8.3,
        "wind_direction_10m": 210,
        "wind_gusts_10m": 12.1,
    }
    current.update(current_overrides or {})
    return WeatherForecastResponse(
        provider=provider,
        data_product=data_product,
        requested_coordinates={"latitude": 40.7, "longitude": -74.0},
        resolved_coordinates={
            "latitude": 40.75,
            "longitude": -74.0,
            "elevation_m": 12.0,
        },
        retrieved_at=RETRIEVED_AT,
        forecast_issued_at=forecast_issued_at,
        cache_age_seconds=0.0,
        units={
            "current": {
                "temperature_2m": "°C",
                "precipitation": "mm",
                "rain": "mm",
                "showers": "mm",
                "wind_speed_10m": "km/h",
                "wind_gusts_10m": "km/h",
            },
            "hourly": hourly_units
            if hourly_units is not None
            else {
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
        current_conditions=current,
        hourly=hourly
        if hourly is not None
        else [
            {
                "valid_time": hourly_valid_time,
                "temperature_2m": 13.8,
                "relative_humidity_2m": 66,
                "precipitation_probability": 30.0,
                "precipitation": 0.4,
                "rain": 0.3,
                "showers": 0.1,
                "weather_code": 3,
                "wind_speed_10m": 7.9,
                "wind_direction_10m": 215,
                "wind_gusts_10m": 11.4,
            }
        ],
        daily=daily
        if daily is not None
        else [
            {
                "valid_time": daily_valid_time,
                "weather_code": 3,
                "temperature_2m_max": 16.0,
                "temperature_2m_min": 9.0,
                "precipitation_sum": 1.2,
                "rain_sum": 1.1,
                "showers_sum": 0.1,
                "precipitation_probability_max": 40.0,
                "wind_speed_10m_max": 15.0,
                "wind_gusts_10m_max": 22.0,
            }
        ],
    )


def test_every_configured_field_maps_to_its_source_value_unit_and_timestamp():
    assessment = WeatherConditionsService().assess(_forecast())
    expected_sections = {
        "current_conditions": (
            "current",
            CURRENT_TIME,
            {
                "temperature_2m": (14.2, "°C", "Provider-reported current conditions"),
                "precipitation": (0.1, "mm", "Provider-reported current conditions"),
                "rain": (0.1, "mm", "Provider-reported current conditions"),
                "showers": (0.0, "mm", "Provider-reported current conditions"),
                "wind_speed_10m": (8.3, "km/h", "Provider-reported current conditions"),
                "wind_gusts_10m": (12.1, "km/h", "Provider-reported current conditions"),
            },
        ),
        "hourly_forecast": (
            "hourly_forecast",
            HOURLY_TIME,
            {
                "precipitation_probability": (
                    30.0,
                    "%",
                    "Forecast precipitation probability",
                ),
                "precipitation": (0.4, "mm", "Forecast precipitation amount"),
                "rain": (0.3, "mm", "Forecast precipitation amount"),
                "showers": (0.1, "mm", "Forecast precipitation amount"),
            },
        ),
        "daily_forecast": (
            "daily_forecast",
            DAILY_TIME,
            {
                "precipitation_probability_max": (
                    40.0,
                    "%",
                    "Forecast precipitation probability",
                ),
                "precipitation_sum": (1.2, "mm", "Forecast precipitation amount"),
                "rain_sum": (1.1, "mm", "Forecast precipitation amount"),
                "showers_sum": (0.1, "mm", "Forecast precipitation amount"),
                "wind_speed_10m_max": (15.0, "km/h", "Forecast wind speed/gusts"),
                "wind_gusts_10m_max": (22.0, "km/h", "Forecast wind speed/gusts"),
                "temperature_2m_min": (9.0, "°C", "Forecast temperature range"),
                "temperature_2m_max": (16.0, "°C", "Forecast temperature range"),
            },
        ),
    }

    for section_name, (expected_period, expected_time, expected_fields) in (
        expected_sections.items()
    ):
        items = getattr(assessment, section_name)
        assert len(items) == len(expected_fields)
        assert {item.field for item in items} == set(expected_fields)
        assert len({item.field for item in items}) == len(items)
        for item in items:
            expected_value, expected_unit, expected_label = expected_fields[item.field]
            assert item.value == expected_value
            assert item.unit == expected_unit
            assert item.field in expected_fields
            assert item.period == expected_period
            assert item.valid_time == expected_time
            assert item.label == expected_label


def test_assessment_preserves_values_units_times_and_provider_attribution():
    assessment = WeatherConditionsService().assess(_forecast())
    current_temperature = next(
        item for item in assessment.current_conditions if item.field == "temperature_2m"
    )
    hourly_amount = next(
        item for item in assessment.hourly_forecast if item.field == "precipitation"
    )
    daily_maximum = next(
        item
        for item in assessment.daily_forecast
        if item.field == "temperature_2m_max"
    )

    assert current_temperature.value == 14.2
    assert current_temperature.unit == "°C"
    assert current_temperature.period == "current"
    assert current_temperature.valid_time == CURRENT_TIME
    assert current_temperature.retrieved_at == RETRIEVED_AT
    assert current_temperature.provider == "Open-Meteo"
    assert current_temperature.data_product == "forecast"

    assert hourly_amount.value == 0.4
    assert hourly_amount.unit == "mm"
    assert hourly_amount.period == "hourly_forecast"
    assert hourly_amount.valid_time == HOURLY_TIME
    assert hourly_amount.label == "Forecast precipitation amount"

    assert daily_maximum.value == 16.0
    assert daily_maximum.unit == "°C"
    assert daily_maximum.period == "daily_forecast"
    assert daily_maximum.valid_time == DAILY_TIME
    assert daily_maximum.label == "Forecast temperature range"
    assert assessment.forecast_issued_at is None


def test_non_null_forecast_issue_time_is_propagated_exactly():
    issue_time = datetime(2026, 11, 20, 16, 45, tzinfo=timezone.utc)

    assessment = WeatherConditionsService().assess(
        _forecast(forecast_issued_at=issue_time)
    )

    assert assessment.forecast_issued_at == issue_time


def test_null_measurements_remain_unavailable_without_zero_substitution():
    forecast = _forecast(
        current_overrides={"precipitation": None},
        hourly=[
            {
                "valid_time": HOURLY_TIME,
                "temperature_2m": 13.8,
                "relative_humidity_2m": 66,
                "precipitation_probability": None,
                "precipitation": None,
                "rain": 0.3,
                "showers": 0.1,
                "weather_code": 3,
                "wind_speed_10m": 7.9,
                "wind_direction_10m": 215,
                "wind_gusts_10m": 11.4,
            }
        ],
    )

    assessment = WeatherConditionsService().assess(forecast)
    unavailable = [
        item
        for group in (
            assessment.current_conditions,
            assessment.hourly_forecast,
        )
        for item in group
        if item.value is None
    ]

    assert {(item.period, item.field) for item in unavailable} == {
        ("current", "precipitation"),
        ("hourly_forecast", "precipitation_probability"),
        ("hourly_forecast", "precipitation"),
    }
    assert all(item.availability == "unavailable" for item in unavailable)
    assert all(
        item.label == "Missing/unavailable measurement" for item in unavailable
    )
    assert next(item for item in unavailable if item.field == "precipitation").unit == "mm"


def test_empty_forecasts_remain_empty_without_fabricated_items():
    assessment = WeatherConditionsService().assess(_forecast(hourly=[], daily=[]))

    assert assessment.current_conditions
    assert assessment.hourly_forecast == ()
    assert assessment.daily_forecast == ()


def test_invalid_input_and_missing_source_unit_are_rejected():
    service = WeatherConditionsService()

    with pytest.raises(WeatherConditionsInputError, match="validated WeatherForecastResponse"):
        service.assess({"provider": "Open-Meteo"})

    forecast = _forecast(hourly_units={"precipitation": "mm"})
    with pytest.raises(WeatherConditionsInputError, match="unit for hourly.precipitation_probability"):
        service.assess(forecast)


@pytest.mark.parametrize(
    ("provenance", "expected_error"),
    [
        ({"provider": ""}, "forecast provider and data product must be present"),
        ({"data_product": ""}, "forecast provider and data product must be present"),
    ],
)
def test_blank_provider_or_product_is_rejected_without_fallback(
    provenance, expected_error
):
    with pytest.raises(WeatherConditionsInputError, match=expected_error):
        WeatherConditionsService().assess(_forecast(**provenance))


@pytest.mark.parametrize(
    ("forecast_kwargs", "expected_path"),
    [
        (
            {"current_overrides": {"valid_time": "not-a-timestamp"}},
            "current_conditions.valid_time",
        ),
        ({"hourly_valid_time": "not-a-timestamp"}, "hourly.0.valid_time"),
        ({"daily_valid_time": "not-a-timestamp"}, "daily.0.valid_time"),
        ({"forecast_issued_at": "not-a-timestamp"}, "forecast_issued_at"),
    ],
)
def test_malformed_source_timestamps_fail_without_fabricated_fallbacks(
    forecast_kwargs, expected_path
):
    with pytest.raises(ValidationError) as error:
        _forecast(**forecast_kwargs)

    assert expected_path in str(error.value)


def test_assessment_is_deterministic_and_emits_no_hazard_or_alert_metrics():
    service = WeatherConditionsService()
    forecast = _forecast()

    first = service.assess(forecast)
    second = service.assess(forecast)
    serialized = first.model_dump()

    assert first == second
    assert set(serialized) == {
        "provider",
        "data_product",
        "retrieved_at",
        "forecast_issued_at",
        "current_conditions",
        "hourly_forecast",
        "daily_forecast",
        "limitations",
    }
    item_fields = {
        "label",
        "period",
        "field",
        "value",
        "unit",
        "availability",
        "valid_time",
        "retrieved_at",
        "provider",
        "data_product",
    }
    for group in (
        serialized["current_conditions"],
        serialized["hourly_forecast"],
        serialized["daily_forecast"],
    ):
        assert all(set(item) == item_fields for item in group)
    assert {
        item.label
        for group in (
            first.current_conditions,
            first.hourly_forecast,
            first.daily_forecast,
        )
        for item in group
    } <= {
        "Provider-reported current conditions",
        "Forecast precipitation probability",
        "Forecast precipitation amount",
        "Forecast wind speed/gusts",
        "Forecast temperature range",
        "Missing/unavailable measurement",
    }
    assert first.limitations == (
        "Weather data is model-derived, not a local instrument observation.",
        "Weather conditions alone do not establish flood danger.",
        "No flood warning, emergency alert, or mission dispatch is generated.",
    )
