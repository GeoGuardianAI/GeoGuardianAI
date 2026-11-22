"""API tests for read-only INDOFLOODS historical analytics."""

from fastapi.testclient import TestClient

from backend.rescue.api import historical_analytics
from backend.rescue.main import app
from backend.rescue.models.historical_analytics import (
    DatasetDateCoverage,
    DurationStatistics,
    HistoricalAnalytics,
)
from backend.rescue.services.historical_analytics_service import (
    DATASET_PROVENANCE,
    INTERPRETATION_NOTES,
    HistoricalAnalyticsDataError,
)


client = TestClient(app)


def _valid_response() -> HistoricalAnalytics:
    return HistoricalAnalytics(
        provenance=DATASET_PROVENANCE,
        source_row_counts=(),
        total_gauge_event_records=0,
        unique_monitoring_gauges=0,
        flood_type_counts=(),
        annual_event_start_counts=(),
        monthly_event_start_counts=(),
        event_duration_distribution=(),
        event_duration_statistics=DurationStatistics(observation_count=0),
        gauge_event_counts=(),
        gauges_without_coordinates=0,
        missing_value_counts=(),
        date_coverage=DatasetDateCoverage(
            first_event_start_date="2020-01-01",
            last_event_start_date="2020-01-01",
            last_event_end_date="2020-01-01",
        ),
        precipitation_statistics=(),
        interpretation_notes=INTERPRETATION_NOTES,
    )


def test_historical_analytics_api_returns_structured_response(monkeypatch):
    def return_analytics():
        return _valid_response()

    monkeypatch.setattr(
        historical_analytics.analytics_service,
        "get_analytics",
        return_analytics,
    )

    response = client.get("/analytics/historical")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == set(HistoricalAnalytics.model_fields)
    assert body["total_gauge_event_records"] == 0
    assert "gauge_event_counts" in body
    assert "precipitation_statistics" in body
    assert "date_coverage" in body


def test_historical_analytics_api_includes_provenance_and_limitations(monkeypatch):
    monkeypatch.setattr(
        historical_analytics.analytics_service,
        "get_analytics",
        _valid_response,
    )

    body = client.get("/analytics/historical").json()

    provenance = body["provenance"]
    assert provenance["title"] == DATASET_PROVENANCE.title
    assert provenance["creators"] == list(DATASET_PROVENANCE.creators)
    assert provenance["publication_year"] == DATASET_PROVENANCE.publication_year
    assert provenance["version_doi"] == DATASET_PROVENANCE.version_doi
    assert provenance["license"] == DATASET_PROVENANCE.license
    assert (
        provenance["associated_paper_citation"]
        == DATASET_PROVENANCE.associated_paper_citation
    )
    assert "do not imply author endorsement" in body["provenance"][
        "derived_analytics_notice"
    ]
    notes = " ".join(body["interpretation_notes"])
    assert "not a unique cross-gauge disaster" in notes
    assert "monitoring gauges, not flood extents" in notes
    assert "Flood Volume (cumec) is excluded" in notes


def test_historical_analytics_api_does_not_expose_unsupported_metrics(monkeypatch):
    monkeypatch.setattr(
        historical_analytics.analytics_service,
        "get_analytics",
        _valid_response,
    )

    body = client.get("/analytics/historical").json()
    unsupported_fields = {
        "unique_disaster_count",
        "affected_population",
        "damage",
        "flood_volume_summary",
        "flood_extent",
        "predictive_risk_score",
    }

    assert unsupported_fields.isdisjoint(body)


def test_historical_analytics_api_maps_data_failure_to_safe_503(monkeypatch):
    def raise_data_error():
        raise HistoricalAnalyticsDataError(
            "Invalid source at C:\\private\\datasets\\INDOFLOODS.csv"
        )

    monkeypatch.setattr(
        historical_analytics.analytics_service,
        "get_analytics",
        raise_data_error,
    )

    response = client.get("/analytics/historical")

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Historical analytics source data is unavailable or invalid."
    }
    assert "private" not in response.text
    assert "INDOFLOODS.csv" not in response.text


def test_historical_analytics_router_is_registered():
    assert "get" in app.openapi()["paths"]["/analytics/historical"]
