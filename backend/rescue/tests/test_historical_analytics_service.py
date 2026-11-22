"""Tests for read-only INDOFLOODS historical analytics."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.rescue.services import historical_analytics_service as analytics_module
from backend.rescue.services.historical_analytics_service import (
    HistoricalAnalyticsDataError,
    HistoricalAnalyticsService,
)


EVENT_ROWS = (
    {
        "EventID": "INDOFLOODS-gauge-1-1",
        "Start Date": "2020-01-03",
        "End Date": "2020-01-04",
        "Peak Flood Level (m)": "3.2",
        "Peak FL Date": "2020-01-04",
        "Num Peak FL": "1",
        "Peak Discharge Q (cumec)": "5.5",
        "Peak Discharge Date": "2020-01-04",
        "Flood Volume (cumec)": "10.5",
        "Event Duration (days)": "2",
        "Time to Peak (days)": "2",
        "Recession Time (day)": "1",
        "Flood Type": "Flood",
    },
    {
        "EventID": "INDOFLOODS-gauge-1-2",
        "Start Date": "2021-02-01",
        "End Date": "2021-02-01",
        "Peak Flood Level (m)": "4.0",
        "Peak FL Date": "2021-02-01",
        "Num Peak FL": "1",
        "Peak Discharge Q (cumec)": "",
        "Peak Discharge Date": "",
        "Flood Volume (cumec)": "",
        "Event Duration (days)": "1",
        "Time to Peak (days)": "1",
        "Recession Time (day)": "1",
        "Flood Type": "Severe Flood",
    },
    {
        "EventID": "INDOFLOODS-gauge-2-1",
        "Start Date": "2021-02-01",
        "End Date": "2021-02-01",
        "Peak Flood Level (m)": "2.5",
        "Peak FL Date": "2021-02-01",
        "Num Peak FL": "1",
        "Peak Discharge Q (cumec)": "",
        "Peak Discharge Date": "",
        "Flood Volume (cumec)": "",
        "Event Duration (days)": "1",
        "Time to Peak (days)": "1",
        "Recession Time (day)": "1",
        "Flood Type": "Flood",
    },
    {
        "EventID": "INDOFLOODS-gauge-3-1",
        "Start Date": "2019-08-01",
        "End Date": "2019-08-02",
        "Peak Flood Level (m)": "9.0",
        "Peak FL Date": "2019-08-02",
        "Num Peak FL": "1",
        "Peak Discharge Q (cumec)": "99",
        "Peak Discharge Date": "2019-08-02",
        "Flood Volume (cumec)": "999",
        "Event Duration (days)": "2",
        "Time to Peak (days)": "2",
        "Recession Time (day)": "1",
        "Flood Type": "Severe Flood",
    },
)

PRECIPITATION_ROWS = tuple(
    {
        "EventID": event["EventID"],
        **{
            f"T{days}d": str(base + days - 1)
            for days in range(1, 11)
        },
    }
    for event, base in zip(EVENT_ROWS, (1, 2, 3, 100))
)
CATCHMENT_ROWS = tuple(
    {
        "GaugeID": gauge_id,
        "Drainage Area": "100",
        "Population Count": "1000",
        "Land cover": "Forest",
        "Soil type": "Soil",
        "lithology type": "Rock",
    }
    for gauge_id in (
        "INDOFLOODS-gauge-1",
        "INDOFLOODS-gauge-2",
        "INDOFLOODS-gauge-3",
    )
)

METADATA_COLUMNS = analytics_module.METADATA_COLUMNS
EVENT_COLUMNS = analytics_module.EVENT_COLUMNS
PRECIPITATION_COLUMNS = analytics_module.PRECIPITATION_COLUMNS
CATCHMENT_COLUMNS = (
    "GaugeID",
    "Drainage Area",
    "Population Count",
    "Land cover",
    "Soil type",
    "lithology type",
)


def _metadata_row(
    gauge_id: str,
    *,
    privacy: str = "Open",
    latitude: str = "12.5",
    longitude: str = "77.5",
) -> dict[str, str]:
    return {
        "GaugeID": gauge_id,
        "Warning Level": "1.0",
        "Danger Level": "2.0",
        "Station": f"Station {gauge_id}",
        "Latitude": latitude,
        "Longitude": longitude,
        "River Name/ Tributory/ SubTributory": "River",
        "Basin": "Basin",
        "State": "State",
        "Start_date": "2000-01-01",
        "End_date": "2022-12-31",
        "Level_Entries": "100",
        "Streamflow_Entries": "90",
        "Privacy": privacy,
        "Source Catchment Area": "10",
        "Catchment Area": "10.5",
        "Area variation (%)": "5",
        "Reliability": "Safe",
    }


def _write_csv(path: Path, fieldnames: tuple[str, ...], rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def source_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    source = tmp_path / "datasets" / "source_data" / "indofloods_v1.0"
    source.mkdir(parents=True)

    gauges = (
        "INDOFLOODS-gauge-1",
        "INDOFLOODS-gauge-2",
        "INDOFLOODS-gauge-3",
    )
    _write_csv(source / analytics_module.EVENTS_FILE, EVENT_COLUMNS, EVENT_ROWS)
    _write_csv(
        source / analytics_module.PRECIPITATION_FILE,
        PRECIPITATION_COLUMNS,
        PRECIPITATION_ROWS,
    )
    _write_csv(
        source / analytics_module.CATCHMENT_FILE,
        CATCHMENT_COLUMNS,
        CATCHMENT_ROWS,
    )
    metadata_rows = [
        _metadata_row(gauge_id, privacy="Restricted" if gauge_id.endswith("-3") else "Open")
        for gauge_id in gauges
    ]
    _write_csv(source / analytics_module.METADATA_FILE, METADATA_COLUMNS, metadata_rows)
    (source / analytics_module.VARIABLES_FILE).write_bytes(b"%PDF-1.7\n%%EOF")

    monkeypatch.setattr(
        analytics_module,
        "EXPECTED_SOURCE_ROW_COUNTS",
        {
            analytics_module.EVENTS_FILE: len(EVENT_ROWS),
            analytics_module.PRECIPITATION_FILE: len(PRECIPITATION_ROWS),
            analytics_module.CATCHMENT_FILE: len(gauges),
            analytics_module.METADATA_FILE: len(gauges),
        },
    )
    return source


def _service(source_directory: Path) -> HistoricalAnalyticsService:
    return HistoricalAnalyticsService(source_directory)


def test_analytics_calculates_counts_trends_and_duration_statistics(source_directory):
    result = _service(source_directory).get_analytics()

    assert result.total_gauge_event_records == 3
    assert result.unique_monitoring_gauges == 2
    assert {
        item.file_name: item.rows for item in result.source_row_counts
    } == {
        analytics_module.EVENTS_FILE: 4,
        analytics_module.PRECIPITATION_FILE: 4,
        analytics_module.CATCHMENT_FILE: 3,
        analytics_module.METADATA_FILE: 3,
    }
    assert [(item.category, item.count) for item in result.flood_type_counts] == [
        ("Flood", 2),
        ("Severe Flood", 1),
    ]
    assert [(item.period, item.count) for item in result.annual_event_start_counts] == [
        ("2020", 1),
        ("2021", 2),
    ]
    monthly = {item.period: item.count for item in result.monthly_event_start_counts}
    assert monthly["2020-01"] == 1
    assert monthly["2020-02"] == 0
    assert monthly["2021-02"] == 2
    assert len(monthly) == 14
    assert [
        (item.duration_days, item.count)
        for item in result.event_duration_distribution
    ] == [(1, 2), (2, 1)]
    assert result.event_duration_statistics.observation_count == 3
    assert result.event_duration_statistics.mean_days == pytest.approx(4 / 3)
    assert result.event_duration_statistics.median_days == 1
    assert result.date_coverage.first_event_start_date == "2020-01-03"
    assert result.date_coverage.last_event_start_date == "2021-02-01"
    assert result.date_coverage.last_event_end_date == "2021-02-01"


def test_gauge_counts_include_station_coordinates_and_only_open_gauges(source_directory):
    result = _service(source_directory).get_analytics()

    gauges = {item.gauge_id: item for item in result.gauge_event_counts}
    assert set(gauges) == {"INDOFLOODS-gauge-1", "INDOFLOODS-gauge-2"}
    assert gauges["INDOFLOODS-gauge-1"].event_count == 2
    assert gauges["INDOFLOODS-gauge-1"].latitude == 12.5
    assert gauges["INDOFLOODS-gauge-1"].longitude == 77.5
    assert result.gauges_without_coordinates == 0


def test_precipitation_summaries_preserve_mm_definitions_and_exclude_restricted(
    source_directory,
):
    result = _service(source_directory).get_analytics()

    t1d = result.precipitation_statistics[0]
    assert t1d.variable == "T1d"
    assert t1d.unit == "mm"
    assert t1d.observation_count == 3
    assert t1d.mean == 2
    assert "one day before" in t1d.definition
    assert all(item.unit == "mm" for item in result.precipitation_statistics)
    assert all(item.observation_count == 3 for item in result.precipitation_statistics)


def test_missing_values_are_counted_without_filling_or_summarizing_flood_volume(
    source_directory,
):
    result = _service(source_directory).get_analytics()

    missing = {item.field: item.count for item in result.missing_value_counts}
    assert missing["Peak Discharge Q (cumec)"] == 2
    assert missing["Peak Discharge Date"] == 2
    assert missing["Flood Volume (cumec)"] == 2
    assert not hasattr(result, "flood_volume_summary")


def test_provenance_records_release_and_non_endorsement_notice(source_directory):
    provenance = _service(source_directory).get_analytics().provenance

    assert provenance.publication_year == 2025
    assert provenance.version_doi == "10.5281/zenodo.14584655"
    assert provenance.license == "CC BY 4.0"
    assert "BAMS" in provenance.associated_paper_citation
    assert "do not imply author endorsement" in provenance.derived_analytics_notice


def test_cached_analytics_is_immutable_and_reused(source_directory):
    service = _service(source_directory)
    first = service.get_analytics()

    with pytest.raises(ValidationError):
        first.total_gauge_event_records = 999
    with pytest.raises(ValidationError):
        first.gauge_event_counts[0].event_count = 999

    second = service.get_analytics()
    assert second is first
    assert second.total_gauge_event_records == 3


def test_failed_calculation_does_not_cache_dataset_and_can_retry(source_directory):
    service = _service(source_directory)
    metadata_path = source_directory / analytics_module.METADATA_FILE
    metadata_rows = list(csv.DictReader(metadata_path.open(encoding="utf-8", newline="")))
    for row in metadata_rows:
        row["Privacy"] = "Restricted"
    _write_csv(metadata_path, METADATA_COLUMNS, metadata_rows)

    with pytest.raises(
        HistoricalAnalyticsDataError,
        match="no Open gauge-event records",
    ):
        service.get_analytics()

    assert service._dataset is None
    assert service._analytics is None

    for row in metadata_rows:
        row["Privacy"] = "Open"
    _write_csv(metadata_path, METADATA_COLUMNS, metadata_rows)

    result = service.get_analytics()

    assert result.total_gauge_event_records == 4
    assert result.unique_monitoring_gauges == 3


def test_invalid_coordinate_is_rejected(source_directory):
    path = source_directory / analytics_module.METADATA_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    rows[0]["Latitude"] = "91"
    _write_csv(path, METADATA_COLUMNS, rows)

    with pytest.raises(HistoricalAnalyticsDataError, match="Latitude outside"):
        _service(source_directory).get_analytics()


def test_invalid_event_date_is_rejected(source_directory):
    path = source_directory / analytics_module.EVENTS_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    rows[0]["Start Date"] = "2020-02-30"
    _write_csv(path, EVENT_COLUMNS, rows)

    with pytest.raises(HistoricalAnalyticsDataError, match="invalid Start Date"):
        _service(source_directory).get_analytics()


def test_nonfinite_measurement_is_rejected(source_directory):
    path = source_directory / analytics_module.EVENTS_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    rows[0]["Peak Flood Level (m)"] = "NaN"
    _write_csv(path, EVENT_COLUMNS, rows)

    with pytest.raises(HistoricalAnalyticsDataError, match="non-finite"):
        _service(source_directory).get_analytics()


@pytest.mark.parametrize(
    ("file_name", "key_field", "rows", "columns"),
    [
        (
            analytics_module.EVENTS_FILE,
            "EventID",
            EVENT_ROWS,
            EVENT_COLUMNS,
        ),
        (
            analytics_module.PRECIPITATION_FILE,
            "EventID",
            PRECIPITATION_ROWS,
            PRECIPITATION_COLUMNS,
        ),
        (
            analytics_module.METADATA_FILE,
            "GaugeID",
            tuple(
                _metadata_row(gauge_id, privacy="Restricted" if gauge_id.endswith("-3") else "Open")
                for gauge_id in (
                    "INDOFLOODS-gauge-1",
                    "INDOFLOODS-gauge-2",
                    "INDOFLOODS-gauge-3",
                )
            ),
            METADATA_COLUMNS,
        ),
        (
            analytics_module.CATCHMENT_FILE,
            "GaugeID",
            CATCHMENT_ROWS,
            CATCHMENT_COLUMNS,
        ),
    ],
)
def test_duplicate_keys_are_rejected(
    source_directory, file_name, key_field, rows, columns
):
    path = source_directory / file_name
    _write_csv(path, columns, [*rows, rows[0]])
    analytics_module.EXPECTED_SOURCE_ROW_COUNTS[file_name] = len(rows) + 1

    with pytest.raises(
        HistoricalAnalyticsDataError,
        match=f"duplicate {key_field}",
    ):
        _service(source_directory).get_analytics()


def test_event_precipitation_join_must_be_complete(source_directory):
    path = source_directory / analytics_module.PRECIPITATION_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    rows[0]["EventID"] = "INDOFLOODS-gauge-1-9"
    _write_csv(path, PRECIPITATION_COLUMNS, rows)

    with pytest.raises(HistoricalAnalyticsDataError, match="Event-to-precipitation"):
        _service(source_directory).get_analytics()


def test_event_metadata_join_must_be_complete(source_directory):
    event_path = source_directory / analytics_module.EVENTS_FILE
    events = list(csv.DictReader(event_path.open(encoding="utf-8", newline="")))
    old_id = events[0]["EventID"]
    events[0]["EventID"] = "INDOFLOODS-gauge-99-1"
    _write_csv(event_path, EVENT_COLUMNS, events)

    precipitation_path = source_directory / analytics_module.PRECIPITATION_FILE
    precipitation = list(
        csv.DictReader(precipitation_path.open(encoding="utf-8", newline=""))
    )
    precipitation[0]["EventID"] = "INDOFLOODS-gauge-99-1"
    _write_csv(precipitation_path, PRECIPITATION_COLUMNS, precipitation)
    assert old_id != events[0]["EventID"]

    with pytest.raises(HistoricalAnalyticsDataError, match="no matching.*GaugeID"):
        _service(source_directory).get_analytics()


def test_missing_source_file_fails_clearly(source_directory):
    (source_directory / analytics_module.VARIABLES_FILE).unlink()

    with pytest.raises(HistoricalAnalyticsDataError, match="not found"):
        _service(source_directory).get_analytics()


def test_official_row_counts_are_validated(source_directory, monkeypatch):
    expected = analytics_module.EXPECTED_SOURCE_ROW_COUNTS.copy()
    expected[analytics_module.EVENTS_FILE] += 1
    monkeypatch.setattr(analytics_module, "EXPECTED_SOURCE_ROW_COUNTS", expected)

    with pytest.raises(HistoricalAnalyticsDataError, match="expected"):
        _service(source_directory).get_analytics()


def test_missing_coordinates_are_not_inferred(source_directory):
    path = source_directory / analytics_module.METADATA_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    rows[0]["Latitude"] = ""
    rows[0]["Longitude"] = ""
    _write_csv(path, METADATA_COLUMNS, rows)

    result = _service(source_directory).get_analytics()
    gauge = next(
        item
        for item in result.gauge_event_counts
        if item.gauge_id == "INDOFLOODS-gauge-1"
    )
    assert gauge.latitude is None
    assert gauge.longitude is None
    assert result.gauges_without_coordinates == 1


def test_default_source_path_is_repository_relative(source_directory, monkeypatch):
    repository_root = source_directory.parents[2]
    monkeypatch.setattr(analytics_module, "REPOSITORY_ROOT", repository_root)

    result = HistoricalAnalyticsService().get_analytics()

    assert result.total_gauge_event_records == 3
