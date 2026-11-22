"""Read-only analytics over the released INDOFLOODS v1.0 source files."""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import mean, median
from threading import Lock

from backend.rescue.models.historical_analytics import (
    CategoryCount,
    DatasetDateCoverage,
    DatasetProvenance,
    DurationFrequency,
    DurationStatistics,
    GaugeEventCount,
    HistoricalAnalytics,
    MissingValueCount,
    PeriodCount,
    PrecipitationStatistics,
    SourceRowCount,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SOURCE_DIRECTORY_NAME = Path("datasets") / "source_data" / "indofloods_v1.0"

EVENTS_FILE = "floodevents_indofloods.csv"
PRECIPITATION_FILE = "precipitation_variables_indofloods.csv"
CATCHMENT_FILE = "catchment_characteristics_indofloods.csv"
METADATA_FILE = "metadata_indofloods.csv"
VARIABLES_FILE = "variables_description_indofloods.pdf"

EXPECTED_SOURCE_ROW_COUNTS = {
    EVENTS_FILE: 4548,
    PRECIPITATION_FILE: 4548,
    CATCHMENT_FILE: 155,
    METADATA_FILE: 214,
}

EVENT_COLUMNS = (
    "EventID",
    "Start Date",
    "End Date",
    "Peak Flood Level (m)",
    "Peak FL Date",
    "Num Peak FL",
    "Peak Discharge Q (cumec)",
    "Peak Discharge Date",
    "Flood Volume (cumec)",
    "Event Duration (days)",
    "Time to Peak (days)",
    "Recession Time (day)",
    "Flood Type",
)
PRECIPITATION_COLUMNS = (
    "EventID",
    "T1d",
    "T2d",
    "T3d",
    "T4d",
    "T5d",
    "T6d",
    "T7d",
    "T8d",
    "T9d",
    "T10d",
)
METADATA_COLUMNS = (
    "GaugeID",
    "Warning Level",
    "Danger Level",
    "Station",
    "Latitude",
    "Longitude",
    "River Name/ Tributory/ SubTributory",
    "Basin",
    "State",
    "Start_date",
    "End_date",
    "Level_Entries",
    "Streamflow_Entries",
    "Privacy",
    "Source Catchment Area",
    "Catchment Area",
    "Area variation (%)",
    "Reliability",
)

EVENT_NUMERIC_COLUMNS = (
    "Peak Flood Level (m)",
    "Num Peak FL",
    "Peak Discharge Q (cumec)",
    "Flood Volume (cumec)",
    "Event Duration (days)",
    "Time to Peak (days)",
    "Recession Time (day)",
)
EVENT_INTEGER_COLUMNS = frozenset(
    {
        "Num Peak FL",
        "Event Duration (days)",
        "Time to Peak (days)",
        "Recession Time (day)",
    }
)
PRECIPITATION_FIELDS = tuple(f"T{days}d" for days in range(1, 11))
METADATA_NUMERIC_COLUMNS = (
    "Warning Level",
    "Danger Level",
    "Latitude",
    "Longitude",
    "Level_Entries",
    "Streamflow_Entries",
    "Source Catchment Area",
    "Catchment Area",
    "Area variation (%)",
)
METADATA_INTEGER_COLUMNS = frozenset({"Level_Entries", "Streamflow_Entries"})
METADATA_DATE_COLUMNS = ("Start_date", "End_date")
CATCHMENT_CATEGORICAL_COLUMNS = frozenset(
    {"KoppenGeiger Climate Type", "Land cover", "Soil type", "lithology type"}
)
FLOOD_TYPES = ("Flood", "Severe Flood")

_EVENT_ID_PATTERN = re.compile(r"^(?P<gauge_id>INDOFLOODS-gauge-\d+)-(?P<serial>\d+)$")
_GAUGE_ID_PATTERN = re.compile(r"^INDOFLOODS-gauge-\d+$")
_ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

PRECIPITATION_DEFINITIONS = {
    "T1d": "Daily precipitation one day before the flood start date.",
    **{
        f"T{days}d": (
            f"Cumulative {days}-day daily precipitation before the flood start date."
        )
        for days in range(2, 11)
    },
}

DATASET_PROVENANCE = DatasetProvenance(
    title=(
        "INDOFLOODS: A Comprehensive Database for Flood Events in India "
        "Enhanced with Catchment Attributes"
    ),
    creators=("Sai Kiran Kuntla", "Manabendra Saharia"),
    publication_year=2025,
    version_doi="10.5281/zenodo.14584655",
    license="CC BY 4.0",
    associated_paper_citation=(
        "Kuntla, S. K., & Saharia, M. (2025). INDOFLOODS: A comprehensive "
        "database for flood events in India enhanced with catchment attributes. "
        "Bulletin of the American Meteorological Society, 106(2), E333-E343. "
        "https://doi.org/10.1175/BAMS-D-24-0008.1"
    ),
    derived_analytics_notice=(
        "Derived analytics are calculated from the released INDOFLOODS v1.0 "
        "dataset and do not imply author endorsement."
    ),
)

INTERPRETATION_NOTES = (
    "Each EventID is a gauge event, not a unique cross-gauge disaster.",
    "Gauge coordinates identify monitoring gauges, not flood extents.",
    "Flood Type is the source threshold category, not a damage-severity scale.",
    "Peak Flood Level is a gauge level with unspecified vertical reference.",
    "Affected population, flood extent, geographic risk scores, and unique "
    "disaster counts are not calculated.",
    "Flood Volume (cumec) is excluded from summaries because its unit and "
    "definition are ambiguous.",
)


class HistoricalAnalyticsDataError(RuntimeError):
    """Raised when the historical source files are missing or invalid."""


@dataclass(frozen=True)
class _Gauge:
    gauge_id: str
    station_name: str | None
    latitude: float | None
    longitude: float | None
    privacy: str


@dataclass(frozen=True)
class _Event:
    event_id: str
    gauge_id: str
    start_date: date
    end_date: date
    flood_type: str
    duration_days: int | None
    precipitation_mm: tuple[float | None, ...]
    numeric_values: tuple[float | int | None, ...]
    missing_fields: tuple[str, ...]


@dataclass(frozen=True)
class _SourceDataset:
    events: tuple[_Event, ...]
    gauges: tuple[_Gauge, ...]
    source_row_counts: tuple[SourceRowCount, ...]
    missing_value_counts: tuple[MissingValueCount, ...]


class HistoricalAnalyticsService:
    """Load, validate, and cache read-only analytics for INDOFLOODS v1.0."""

    def __init__(self, source_directory: Path | str | None = None) -> None:
        self._source_directory = (
            Path(source_directory)
            if source_directory is not None
            else REPOSITORY_ROOT / SOURCE_DIRECTORY_NAME
        )
        self._lock = Lock()
        self._dataset: _SourceDataset | None = None
        self._analytics: HistoricalAnalytics | None = None

    def get_analytics(self) -> HistoricalAnalytics:
        """Return cached immutable analytics for Open gauge events."""
        with self._lock:
            if self._dataset is not None and self._analytics is not None:
                return self._analytics

            dataset = self._dataset
            if dataset is None:
                dataset = self._load_dataset()
            analytics = self._calculate_analytics(dataset)

            self._dataset = dataset
            self._analytics = analytics
            return self._analytics

    def _load_dataset(self) -> _SourceDataset:
        event_rows = _read_csv(
            self._source_directory,
            EVENTS_FILE,
            EVENT_COLUMNS,
        )
        precipitation_rows = _read_csv(
            self._source_directory,
            PRECIPITATION_FILE,
            PRECIPITATION_COLUMNS,
        )
        catchment_rows = _read_csv(
            self._source_directory,
            CATCHMENT_FILE,
            ("GaugeID",),
        )
        metadata_rows = _read_csv(
            self._source_directory,
            METADATA_FILE,
            METADATA_COLUMNS,
        )
        _validate_pdf(self._source_directory / VARIABLES_FILE)

        source_row_counts = (
            SourceRowCount(file_name=EVENTS_FILE, rows=len(event_rows)),
            SourceRowCount(file_name=PRECIPITATION_FILE, rows=len(precipitation_rows)),
            SourceRowCount(file_name=CATCHMENT_FILE, rows=len(catchment_rows)),
            SourceRowCount(file_name=METADATA_FILE, rows=len(metadata_rows)),
        )
        _validate_source_row_counts(source_row_counts)

        event_by_id = _index_unique_rows(event_rows, EVENTS_FILE, "EventID")
        precipitation_by_id = _index_unique_rows(
            precipitation_rows,
            PRECIPITATION_FILE,
            "EventID",
        )
        catchment_by_gauge = _index_unique_rows(
            catchment_rows,
            CATCHMENT_FILE,
            "GaugeID",
        )
        metadata_by_gauge = _index_unique_rows(
            metadata_rows,
            METADATA_FILE,
            "GaugeID",
        )

        _validate_key_sets(
            set(event_by_id),
            set(precipitation_by_id),
            EVENTS_FILE,
            PRECIPITATION_FILE,
        )
        if not event_by_id:
            raise HistoricalAnalyticsDataError(
                f"{EVENTS_FILE} contains no gauge-event records."
            )

        gauges = {
            gauge_id: _parse_gauge(gauge_id, row)
            for gauge_id, row in metadata_by_gauge.items()
        }
        missing_counts = {field: 0 for field in EVENT_COLUMNS}
        events: list[_Event] = []
        all_event_gauges: set[str] = set()

        for event_id, row in event_by_id.items():
            match = _EVENT_ID_PATTERN.fullmatch(event_id)
            if match is None:
                raise HistoricalAnalyticsDataError(
                    f"{EVENTS_FILE} contains invalid EventID {event_id!r}."
                )
            gauge_id = match.group("gauge_id")
            all_event_gauges.add(gauge_id)

            gauge = gauges.get(gauge_id)
            if gauge is None:
                raise HistoricalAnalyticsDataError(
                    f"{EVENTS_FILE} EventID {event_id!r} has no matching "
                    f"{METADATA_FILE} GaugeID."
                )

            precipitation_row = precipitation_by_id[event_id]
            precipitation = tuple(
                _parse_optional_number(
                    precipitation_row[field],
                    file_name=PRECIPITATION_FILE,
                    row_key=event_id,
                    field=field,
                )
                for field in PRECIPITATION_FIELDS
            )

            parsed_event = _parse_event(
                event_id=event_id,
                gauge_id=gauge_id,
                row=row,
                precipitation_mm=precipitation,
            )
            if gauge.privacy == "Restricted":
                continue

            events.append(parsed_event)
            for field in parsed_event.missing_fields:
                missing_counts[field] += 1

        open_gauge_ids = {event.gauge_id for event in events}
        if not open_gauge_ids.issubset(catchment_by_gauge):
            missing_catchments = sorted(open_gauge_ids - set(catchment_by_gauge))
            raise HistoricalAnalyticsDataError(
                f"Open event gauges are missing from {CATCHMENT_FILE}: "
                f"{', '.join(missing_catchments)}."
            )

        for row in catchment_rows:
            _validate_catchment_row(row)

        source_gauges = tuple(
            gauges[gauge_id] for gauge_id in sorted(open_gauge_ids)
        )
        missing_value_counts = tuple(
            MissingValueCount(field=field, count=missing_counts[field])
            for field in EVENT_COLUMNS
        )
        return _SourceDataset(
            events=tuple(events),
            gauges=source_gauges,
            source_row_counts=source_row_counts,
            missing_value_counts=missing_value_counts,
        )

    @staticmethod
    def _calculate_analytics(dataset: _SourceDataset) -> HistoricalAnalytics:
        events = dataset.events
        if not events:
            raise HistoricalAnalyticsDataError(
                "The source contains no Open gauge-event records to analyze."
            )

        annual_counts = Counter(event.start_date.year for event in events)
        monthly_counts = Counter(
            event.start_date.strftime("%Y-%m") for event in events
        )
        first_start = min(event.start_date for event in events)
        last_start = max(event.start_date for event in events)
        last_end = max(event.end_date for event in events)

        annual_event_start_counts = tuple(
            PeriodCount(period=str(year), count=annual_counts[year])
            for year in range(first_start.year, last_start.year + 1)
        )
        monthly_event_start_counts = tuple(
            PeriodCount(period=period, count=monthly_counts[period])
            for period in _month_periods(first_start, last_start)
        )

        durations = [
            event.duration_days
            for event in events
            if event.duration_days is not None
        ]
        duration_distribution = Counter(durations)
        duration_statistics = DurationStatistics(
            observation_count=len(durations),
            minimum_days=min(durations) if durations else None,
            mean_days=mean(durations) if durations else None,
            median_days=median(durations) if durations else None,
            maximum_days=max(durations) if durations else None,
        )

        events_by_gauge = Counter(event.gauge_id for event in events)
        gauges_by_id = {gauge.gauge_id: gauge for gauge in dataset.gauges}
        gauge_event_counts = tuple(
            GaugeEventCount(
                gauge_id=gauge_id,
                station_name=gauges_by_id[gauge_id].station_name,
                latitude=gauges_by_id[gauge_id].latitude,
                longitude=gauges_by_id[gauge_id].longitude,
                event_count=events_by_gauge[gauge_id],
            )
            for gauge_id in sorted(events_by_gauge)
        )

        precipitation_statistics = tuple(
            _summarize_precipitation(events, index, field)
            for index, field in enumerate(PRECIPITATION_FIELDS)
        )
        return HistoricalAnalytics(
            provenance=DATASET_PROVENANCE,
            source_row_counts=dataset.source_row_counts,
            total_gauge_event_records=len(events),
            unique_monitoring_gauges=len(events_by_gauge),
            flood_type_counts=tuple(
                CategoryCount(
                    category=flood_type,
                    count=sum(event.flood_type == flood_type for event in events),
                )
                for flood_type in FLOOD_TYPES
            ),
            annual_event_start_counts=annual_event_start_counts,
            monthly_event_start_counts=monthly_event_start_counts,
            event_duration_distribution=tuple(
                DurationFrequency(duration_days=days, count=count)
                for days, count in sorted(duration_distribution.items())
            ),
            event_duration_statistics=duration_statistics,
            gauge_event_counts=gauge_event_counts,
            gauges_without_coordinates=sum(
                gauge.latitude is None or gauge.longitude is None
                for gauge in dataset.gauges
                if gauge.gauge_id in events_by_gauge
            ),
            missing_value_counts=dataset.missing_value_counts,
            date_coverage=DatasetDateCoverage(
                first_event_start_date=first_start.isoformat(),
                last_event_start_date=last_start.isoformat(),
                last_event_end_date=last_end.isoformat(),
            ),
            precipitation_statistics=precipitation_statistics,
            interpretation_notes=INTERPRETATION_NOTES,
        )


def _read_csv(
    source_directory: Path,
    file_name: str,
    required_columns: tuple[str, ...],
) -> list[dict[str, str]]:
    path = source_directory / file_name
    if not path.is_file():
        raise HistoricalAnalyticsDataError(
            f"Required INDOFLOODS source file not found: {path}"
        )
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            fieldnames = reader.fieldnames
            if not fieldnames:
                raise HistoricalAnalyticsDataError(
                    f"{file_name} has no CSV header."
                )
            if len(fieldnames) != len(set(fieldnames)):
                raise HistoricalAnalyticsDataError(
                    f"{file_name} contains duplicate column names."
                )
            missing_columns = sorted(set(required_columns) - set(fieldnames))
            if missing_columns:
                raise HistoricalAnalyticsDataError(
                    f"{file_name} is missing required columns: "
                    f"{', '.join(missing_columns)}."
                )
            rows: list[dict[str, str]] = []
            for row_number, row in enumerate(reader, start=2):
                if None in row or any(value is None for value in row.values()):
                    raise HistoricalAnalyticsDataError(
                        f"{file_name} row {row_number} has an invalid number "
                        "of columns."
                    )
                rows.append(row)
            return rows
    except HistoricalAnalyticsDataError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise HistoricalAnalyticsDataError(
            f"Unable to read valid CSV data from {path}."
        ) from exc


def _validate_pdf(path: Path) -> None:
    if not path.is_file():
        raise HistoricalAnalyticsDataError(
            f"Required INDOFLOODS source file not found: {path}"
        )
    try:
        contents = path.read_bytes()
    except OSError as exc:
        raise HistoricalAnalyticsDataError(
            f"Unable to read the INDOFLOODS variable guide: {path}"
        ) from exc
    if not contents.startswith(b"%PDF-") or b"%%EOF" not in contents[-2048:]:
        raise HistoricalAnalyticsDataError(
            f"{VARIABLES_FILE} is not a valid PDF file."
        )


def _validate_source_row_counts(
    row_counts: tuple[SourceRowCount, ...],
) -> None:
    for item in row_counts:
        expected = EXPECTED_SOURCE_ROW_COUNTS[item.file_name]
        if item.rows != expected:
            raise HistoricalAnalyticsDataError(
                f"{item.file_name} has {item.rows} rows; expected {expected} "
                "for the released INDOFLOODS v1.0 dataset."
            )


def _index_unique_rows(
    rows: list[dict[str, str]],
    file_name: str,
    key_field: str,
) -> dict[str, dict[str, str]]:
    indexed: dict[str, dict[str, str]] = {}
    for row_number, row in enumerate(rows, start=2):
        key = row[key_field]
        if not key:
            raise HistoricalAnalyticsDataError(
                f"{file_name} row {row_number} has an empty {key_field}."
            )
        if key in indexed:
            raise HistoricalAnalyticsDataError(
                f"{file_name} contains duplicate {key_field} {key!r}."
            )
        indexed[key] = row
    return indexed


def _validate_key_sets(
    event_ids: set[str],
    precipitation_ids: set[str],
    event_file: str,
    precipitation_file: str,
) -> None:
    missing_precipitation = sorted(event_ids - precipitation_ids)
    orphan_precipitation = sorted(precipitation_ids - event_ids)
    if missing_precipitation or orphan_precipitation:
        details = []
        if missing_precipitation:
            details.append(
                f"{len(missing_precipitation)} event IDs missing in "
                f"{precipitation_file}"
            )
        if orphan_precipitation:
            details.append(
                f"{len(orphan_precipitation)} precipitation IDs missing in "
                f"{event_file}"
            )
        raise HistoricalAnalyticsDataError(
            "Event-to-precipitation join is invalid: " + "; ".join(details) + "."
        )


def _parse_gauge(gauge_id: str, row: dict[str, str]) -> _Gauge:
    if _GAUGE_ID_PATTERN.fullmatch(gauge_id) is None:
        raise HistoricalAnalyticsDataError(
            f"{METADATA_FILE} contains invalid GaugeID {gauge_id!r}."
        )

    for field in METADATA_NUMERIC_COLUMNS:
        number = _parse_optional_number(
            row[field],
            file_name=METADATA_FILE,
            row_key=gauge_id,
            field=field,
            integer=field in METADATA_INTEGER_COLUMNS,
        )
        if field in {"Latitude", "Longitude"} and number is not None:
            lower, upper = (-90.0, 90.0) if field == "Latitude" else (-180.0, 180.0)
            if not lower <= number <= upper:
                raise HistoricalAnalyticsDataError(
                    f"{METADATA_FILE} GaugeID {gauge_id!r} has {field} "
                    f"outside [{lower}, {upper}]."
                )

    latitude_text = row["Latitude"].strip()
    longitude_text = row["Longitude"].strip()
    if bool(latitude_text) != bool(longitude_text):
        raise HistoricalAnalyticsDataError(
            f"{METADATA_FILE} GaugeID {gauge_id!r} has only one coordinate."
        )

    for field in METADATA_DATE_COLUMNS:
        if row[field].strip():
            _parse_date(
                row[field],
                file_name=METADATA_FILE,
                row_key=gauge_id,
                field=field,
            )
    if row["Start_date"].strip() and row["End_date"].strip():
        if _parse_date(
            row["Start_date"],
            file_name=METADATA_FILE,
            row_key=gauge_id,
            field="Start_date",
        ) > _parse_date(
            row["End_date"],
            file_name=METADATA_FILE,
            row_key=gauge_id,
            field="End_date",
        ):
            raise HistoricalAnalyticsDataError(
                f"{METADATA_FILE} GaugeID {gauge_id!r} has reversed coverage dates."
            )

    privacy = row["Privacy"].strip()
    if privacy not in {"Open", "Restricted"}:
        raise HistoricalAnalyticsDataError(
            f"{METADATA_FILE} GaugeID {gauge_id!r} has invalid Privacy value."
        )
    latitude = (
        float(latitude_text)
        if latitude_text
        else None
    )
    longitude = (
        float(longitude_text)
        if longitude_text
        else None
    )
    station_name = row["Station"].strip() or None
    return _Gauge(
        gauge_id=gauge_id,
        station_name=station_name,
        latitude=latitude,
        longitude=longitude,
        privacy=privacy,
    )


def _parse_event(
    *,
    event_id: str,
    gauge_id: str,
    row: dict[str, str],
    precipitation_mm: tuple[float | None, ...],
) -> _Event:
    start_date = _parse_date(
        row["Start Date"],
        file_name=EVENTS_FILE,
        row_key=event_id,
        field="Start Date",
    )
    end_date = _parse_date(
        row["End Date"],
        file_name=EVENTS_FILE,
        row_key=event_id,
        field="End Date",
    )
    if end_date < start_date:
        raise HistoricalAnalyticsDataError(
            f"{EVENTS_FILE} EventID {event_id!r} has reversed event dates."
        )

    for field in ("Peak FL Date", "Peak Discharge Date"):
        if row[field].strip():
            event_date = _parse_date(
                row[field],
                file_name=EVENTS_FILE,
                row_key=event_id,
                field=field,
            )
            if not start_date <= event_date <= end_date:
                raise HistoricalAnalyticsDataError(
                    f"{EVENTS_FILE} EventID {event_id!r} has {field} outside "
                    "the event date range."
                )

    flood_type = row["Flood Type"].strip()
    if flood_type not in FLOOD_TYPES:
        raise HistoricalAnalyticsDataError(
            f"{EVENTS_FILE} EventID {event_id!r} has unsupported Flood Type."
        )

    numeric_values: list[float | int | None] = []
    for field in EVENT_NUMERIC_COLUMNS:
        numeric_values.append(
            _parse_optional_number(
                row[field],
                file_name=EVENTS_FILE,
                row_key=event_id,
                field=field,
                integer=field in EVENT_INTEGER_COLUMNS,
            )
        )
    duration_index = EVENT_NUMERIC_COLUMNS.index("Event Duration (days)")
    duration = numeric_values[duration_index]

    return _Event(
        event_id=event_id,
        gauge_id=gauge_id,
        start_date=start_date,
        end_date=end_date,
        flood_type=flood_type,
        duration_days=duration if isinstance(duration, int) else None,
        precipitation_mm=precipitation_mm,
        numeric_values=tuple(numeric_values),
        missing_fields=tuple(
            field for field in EVENT_COLUMNS if not row[field].strip()
        ),
    )


def _validate_catchment_row(row: dict[str, str]) -> None:
    gauge_id = row["GaugeID"]
    if _GAUGE_ID_PATTERN.fullmatch(gauge_id) is None:
        raise HistoricalAnalyticsDataError(
            f"{CATCHMENT_FILE} contains invalid GaugeID {gauge_id!r}."
        )
    for field, value in row.items():
        if field == "GaugeID" or field in CATCHMENT_CATEGORICAL_COLUMNS:
            continue
        _parse_optional_number(
            value,
            file_name=CATCHMENT_FILE,
            row_key=gauge_id,
            field=field,
        )


def _parse_date(
    value: str,
    *,
    file_name: str,
    row_key: str,
    field: str,
) -> date:
    if _ISO_DATE_PATTERN.fullmatch(value) is None:
        raise HistoricalAnalyticsDataError(
            f"{file_name} record {row_key!r} has invalid {field} date."
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HistoricalAnalyticsDataError(
            f"{file_name} record {row_key!r} has invalid {field} date."
        ) from exc


def _parse_optional_number(
    value: str,
    *,
    file_name: str,
    row_key: str,
    field: str,
    integer: bool = False,
) -> float | int | None:
    normalized = value.strip()
    if not normalized:
        return None
    try:
        parsed = float(normalized)
    except (TypeError, ValueError, OverflowError) as exc:
        raise HistoricalAnalyticsDataError(
            f"{file_name} record {row_key!r} has invalid numeric value for "
            f"{field}."
        ) from exc
    if not math.isfinite(parsed):
        raise HistoricalAnalyticsDataError(
            f"{file_name} record {row_key!r} has non-finite numeric value for "
            f"{field}."
        )
    if integer:
        if not parsed.is_integer():
            raise HistoricalAnalyticsDataError(
                f"{file_name} record {row_key!r} has non-integer value for "
                f"{field}."
            )
        return int(parsed)
    return parsed


def _month_periods(first_date: date, last_date: date) -> tuple[str, ...]:
    year = first_date.year
    month = first_date.month
    periods: list[str] = []
    while (year, month) <= (last_date.year, last_date.month):
        periods.append(f"{year:04d}-{month:02d}")
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return tuple(periods)


def _summarize_precipitation(
    events: tuple[_Event, ...],
    index: int,
    field: str,
) -> PrecipitationStatistics:
    values = [
        event.precipitation_mm[index]
        for event in events
        if event.precipitation_mm[index] is not None
    ]
    return PrecipitationStatistics(
        variable=field,
        unit="mm",
        definition=PRECIPITATION_DEFINITIONS[field],
        observation_count=len(values),
        missing_count=len(events) - len(values),
        minimum=min(values) if values else None,
        mean=mean(values) if values else None,
        median=median(values) if values else None,
        maximum=max(values) if values else None,
    )
