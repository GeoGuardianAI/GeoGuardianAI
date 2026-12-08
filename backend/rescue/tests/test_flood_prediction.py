import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.rescue.main import app
from scripts.flood_prediction.predict import (
    FLOOD_PREDICTION_UNAVAILABLE_DETAIL,
    FloodPredictionUnavailable,
    predict_flood,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
client = TestClient(app)
VALID_REQUEST = {
    f"T{days}d": float(days)
    for days in range(1, 11)
}


def test_flood_prediction_request_returns_unavailable():
    response = client.post("/predict-flood", json=VALID_REQUEST)

    assert response.status_code == 503
    assert response.json() == {"detail": FLOOD_PREDICTION_UNAVAILABLE_DETAIL}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {**VALID_REQUEST, "T10d": "not-a-number"},
        {**VALID_REQUEST, "unexpected_feature": 1},
    ],
)
def test_invalid_flood_prediction_requests_keep_validation_responses(payload):
    response = client.post("/predict-flood", json=payload)

    assert response.status_code == 422


def test_predictor_fails_closed_instead_of_zero_filling_missing_features():
    with pytest.raises(FloodPredictionUnavailable, match="feature contract"):
        predict_flood({"T1d": 12.0})


def test_application_import_and_startup_do_not_load_or_require_flood_artifacts(
    tmp_path,
):
    script = textwrap.dedent(
        """
        import joblib
        from pathlib import Path

        original_is_file = Path.is_file

        def report_flood_artifacts_missing(path):
            if path.name in {
                "flood_prediction_model.pkl",
                "flood_prediction_features.pkl",
            }:
                return False
            return original_is_file(path)

        def reject_pickle_loading(*args, **kwargs):
            raise AssertionError("Flood pickle artifacts must not be loaded.")

        Path.is_file = report_flood_artifacts_missing
        joblib.load = reject_pickle_loading

        from fastapi.testclient import TestClient
        from backend.rescue.main import app

        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/analytics/historical").status_code == 200
            response = client.post(
                "/predict-flood",
                json={f"T{days}d": float(days) for days in range(1, 11)},
            )
            assert response.status_code == 503
        """
    )
    environment = os.environ.copy()
    environment["GEOGUARDIAN_DATABASE_PATH"] = str(tmp_path / "rescue.sqlite3")
    environment["GEOGUARDIAN_DETECTION_DATABASE_PATH"] = str(
        tmp_path / "detection.sqlite3"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
