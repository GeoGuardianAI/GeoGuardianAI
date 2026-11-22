"""Deterministic descriptive assessments of validated weather forecast data."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from backend.rescue.models.weather import (
    CurrentWeather,
    DailyWeather,
    HourlyWeather,
    WeatherForecastResponse,
)
from backend.rescue.models.weather_conditions import (
    ConditionLabel,
    WeatherConditionItem,
    WeatherConditionsAssessment,
)


class WeatherConditionsInputError(ValueError):
    """The supplied validated forecast cannot be assessed consistently."""


_CURRENT_FIELDS: tuple[tuple[str, ConditionLabel], ...] = (
    ("temperature_2m", "Provider-reported current conditions"),
    ("precipitation", "Provider-reported current conditions"),
    ("rain", "Provider-reported current conditions"),
    ("showers", "Provider-reported current conditions"),
    ("wind_speed_10m", "Provider-reported current conditions"),
    ("wind_gusts_10m", "Provider-reported current conditions"),
)
_HOURLY_FIELDS: tuple[tuple[str, ConditionLabel], ...] = (
    ("precipitation_probability", "Forecast precipitation probability"),
    ("precipitation", "Forecast precipitation amount"),
    ("rain", "Forecast precipitation amount"),
    ("showers", "Forecast precipitation amount"),
)
_DAILY_FIELDS: tuple[tuple[str, ConditionLabel], ...] = (
    ("precipitation_probability_max", "Forecast precipitation probability"),
    ("precipitation_sum", "Forecast precipitation amount"),
    ("rain_sum", "Forecast precipitation amount"),
    ("showers_sum", "Forecast precipitation amount"),
    ("wind_speed_10m_max", "Forecast wind speed/gusts"),
    ("wind_gusts_10m_max", "Forecast wind speed/gusts"),
    ("temperature_2m_min", "Forecast temperature range"),
    ("temperature_2m_max", "Forecast temperature range"),
)
_LIMITATIONS = (
    "Weather data is model-derived, not a local instrument observation.",
    "Weather conditions alone do not establish flood danger.",
    "No flood warning, emergency alert, or mission dispatch is generated.",
)


class WeatherConditionsService:
    """Transform a validated provider response without network or clock access."""

    def assess(
        self, forecast: WeatherForecastResponse
    ) -> WeatherConditionsAssessment:
        if not isinstance(forecast, WeatherForecastResponse):
            raise WeatherConditionsInputError(
                "forecast must be a validated WeatherForecastResponse"
            )
        if not forecast.provider.strip() or not forecast.data_product.strip():
            raise WeatherConditionsInputError(
                "forecast provider and data product must be present"
            )

        return WeatherConditionsAssessment(
            provider=forecast.provider,
            data_product=forecast.data_product,
            retrieved_at=forecast.retrieved_at,
            forecast_issued_at=forecast.forecast_issued_at,
            current_conditions=self._items(
                forecast,
                section="current",
                period="current",
                records=(forecast.current_conditions,),
                fields=_CURRENT_FIELDS,
            ),
            hourly_forecast=self._items(
                forecast,
                section="hourly",
                period="hourly_forecast",
                records=forecast.hourly,
                fields=_HOURLY_FIELDS,
            ),
            daily_forecast=self._items(
                forecast,
                section="daily",
                period="daily_forecast",
                records=forecast.daily,
                fields=_DAILY_FIELDS,
            ),
            limitations=_LIMITATIONS,
        )

    @staticmethod
    def _items(
        forecast: WeatherForecastResponse,
        *,
        section: Literal["current", "hourly", "daily"],
        period: Literal["current", "hourly_forecast", "daily_forecast"],
        records: Iterable[CurrentWeather | HourlyWeather | DailyWeather],
        fields: tuple[tuple[str, ConditionLabel], ...],
    ) -> tuple[WeatherConditionItem, ...]:
        units: dict[str, str] = getattr(forecast.units, section)
        items: list[WeatherConditionItem] = []
        for record in records:
            for field, descriptive_label in fields:
                unit = units.get(field)
                if not isinstance(unit, str) or not unit.strip():
                    raise WeatherConditionsInputError(
                        f"forecast unit for {section}.{field} is unavailable"
                    )

                value = getattr(record, field)
                unavailable = value is None
                items.append(
                    WeatherConditionItem(
                        label=(
                            "Missing/unavailable measurement"
                            if unavailable
                            else descriptive_label
                        ),
                        period=period,
                        field=field,
                        value=value,
                        unit=unit,
                        availability="unavailable" if unavailable else "available",
                        valid_time=record.valid_time,
                        retrieved_at=forecast.retrieved_at,
                        provider=forecast.provider,
                        data_product=forecast.data_product,
                    )
                )
        return tuple(items)
