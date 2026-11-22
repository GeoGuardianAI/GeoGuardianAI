"""Immutable response models for historical disaster analytics."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class HistoricalAnalyticsModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DatasetProvenance(HistoricalAnalyticsModel):
    title: str
    creators: tuple[str, ...]
    publication_year: int
    version_doi: str
    license: str
    associated_paper_citation: str
    derived_analytics_notice: str


class SourceRowCount(HistoricalAnalyticsModel):
    file_name: str
    rows: int = Field(ge=0)


class CategoryCount(HistoricalAnalyticsModel):
    category: str
    count: int = Field(ge=0)


class PeriodCount(HistoricalAnalyticsModel):
    period: str
    count: int = Field(ge=0)


class DurationFrequency(HistoricalAnalyticsModel):
    duration_days: int = Field(ge=0)
    count: int = Field(ge=0)


class DurationStatistics(HistoricalAnalyticsModel):
    observation_count: int = Field(ge=0)
    minimum_days: float | None = Field(default=None, allow_inf_nan=False)
    mean_days: float | None = Field(default=None, allow_inf_nan=False)
    median_days: float | None = Field(default=None, allow_inf_nan=False)
    maximum_days: float | None = Field(default=None, allow_inf_nan=False)


class GaugeEventCount(HistoricalAnalyticsModel):
    gauge_id: str
    station_name: str | None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    event_count: int = Field(ge=0)


class MissingValueCount(HistoricalAnalyticsModel):
    field: str
    count: int = Field(ge=0)


class PrecipitationStatistics(HistoricalAnalyticsModel):
    variable: str
    unit: str
    definition: str
    observation_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    mean: float | None = Field(default=None, allow_inf_nan=False)
    median: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)


class DatasetDateCoverage(HistoricalAnalyticsModel):
    first_event_start_date: str
    last_event_start_date: str
    last_event_end_date: str


class HistoricalAnalytics(HistoricalAnalyticsModel):
    provenance: DatasetProvenance
    source_row_counts: tuple[SourceRowCount, ...]
    total_gauge_event_records: int = Field(ge=0)
    unique_monitoring_gauges: int = Field(ge=0)
    flood_type_counts: tuple[CategoryCount, ...]
    annual_event_start_counts: tuple[PeriodCount, ...]
    monthly_event_start_counts: tuple[PeriodCount, ...]
    event_duration_distribution: tuple[DurationFrequency, ...]
    event_duration_statistics: DurationStatistics
    gauge_event_counts: tuple[GaugeEventCount, ...]
    gauges_without_coordinates: int = Field(ge=0)
    missing_value_counts: tuple[MissingValueCount, ...]
    date_coverage: DatasetDateCoverage
    precipitation_statistics: tuple[PrecipitationStatistics, ...]
    interpretation_notes: tuple[str, ...]
