"""Immutable response models for descriptive weather-condition assessments."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WeatherConditionsModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


ConditionLabel = Literal[
    "Provider-reported current conditions",
    "Forecast precipitation probability",
    "Forecast precipitation amount",
    "Forecast wind speed/gusts",
    "Forecast temperature range",
    "Missing/unavailable measurement",
]


class WeatherConditionItem(WeatherConditionsModel):
    label: ConditionLabel
    period: Literal["current", "hourly_forecast", "daily_forecast"]
    field: str
    value: float | None = Field(..., allow_inf_nan=False)
    unit: str = Field(min_length=1)
    availability: Literal["available", "unavailable"]
    valid_time: datetime
    retrieved_at: datetime
    provider: str = Field(min_length=1)
    data_product: str = Field(min_length=1)

    @model_validator(mode="after")
    def availability_matches_value(self) -> WeatherConditionItem:
        is_unavailable = self.value is None
        if is_unavailable != (self.availability == "unavailable"):
            raise ValueError("availability must match whether value is null")
        if is_unavailable != (self.label == "Missing/unavailable measurement"):
            raise ValueError("label must identify unavailable measurements")
        return self

    @model_validator(mode="after")
    def timestamps_are_utc(self) -> WeatherConditionItem:
        for timestamp in (self.valid_time, self.retrieved_at):
            if (
                timestamp.tzinfo is None
                or timestamp.utcoffset() != timezone.utc.utcoffset(timestamp)
            ):
                raise ValueError("assessment timestamps must be UTC")
        return self


class WeatherConditionsAssessment(WeatherConditionsModel):
    provider: str = Field(min_length=1)
    data_product: str = Field(min_length=1)
    retrieved_at: datetime
    forecast_issued_at: datetime | None = None
    current_conditions: tuple[WeatherConditionItem, ...]
    hourly_forecast: tuple[WeatherConditionItem, ...]
    daily_forecast: tuple[WeatherConditionItem, ...]
    limitations: tuple[str, ...]

    @model_validator(mode="after")
    def timestamps_are_utc(self) -> WeatherConditionsAssessment:
        for timestamp in (self.retrieved_at, self.forecast_issued_at):
            if timestamp is not None and (
                timestamp.tzinfo is None
                or timestamp.utcoffset() != timezone.utc.utcoffset(timestamp)
            ):
                raise ValueError("assessment timestamps must be UTC")
        return self
