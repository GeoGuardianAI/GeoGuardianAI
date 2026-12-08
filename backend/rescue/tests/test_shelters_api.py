"""API tests for the rescue shelter endpoint."""

from fastapi.testclient import TestClient

from backend.rescue.api import shelters
from backend.rescue.main import app
from backend.rescue.services import shelter_service

client = TestClient(app)


def test_nearest_shelter_returns_shelter_data() -> None:
    response = client.get(
        "/nearest-shelter", params={"latitude": 40.7128, "longitude": -74.0060}
    )

    assert response.status_code == 200
    data = response.json()
    assert data["data_source"] == "DEMO_SEED"
    assert data["shelter_id"] == "shelter-nyc-01"
    assert data["name"] == "Lower Manhattan Community Shelter"
    assert data["latitude"] == 40.7128
    assert data["longitude"] == -74.006
    assert data["capacity"] == 300
    assert data["available_capacity"] == 120
    assert data["status"] == "ACCEPTING_EVACUEES"
    assert data["distance_km"] == 0


def test_nearest_shelter_response_has_correct_structure() -> None:
    response = client.get(
        "/nearest-shelter", params={"latitude": 40.7128, "longitude": -74.0060}
    )

    assert response.status_code == 200
    assert set(response.json()) == {
        "data_source",
        "shelter_id",
        "name",
        "latitude",
        "longitude",
        "capacity",
        "available_capacity",
        "status",
        "distance_km",
    }


def test_shelter_list_and_nearest_endpoints_use_compatible_fields() -> None:
    listing = client.get("/shelters")
    nearest = client.get(
        "/nearest-shelter", params={"latitude": 40.7128, "longitude": -74.0060}
    )

    assert listing.status_code == nearest.status_code == 200
    assert len(listing.json()) == 9
    assert set(nearest.json()) - {"distance_km"} == set(listing.json()[0])
    assert {item["shelter_id"] for item in listing.json()} >= {
        "shelter-nyc-01",
        "shelter-blr-01",
    }


def test_shelter_registry_responses_identify_demo_seed_data() -> None:
    for path in ("/shelters", "/available-shelters"):
        response = client.get(path)

        assert response.status_code == 200
        assert response.json()
        assert all(item["data_source"] == "DEMO_SEED" for item in response.json())


def test_invalid_latitude_returns_422() -> None:
    response = client.get(
        "/nearest-shelter", params={"latitude": 90.1, "longitude": -74.0060}
    )

    assert response.status_code == 422


def test_invalid_longitude_returns_422() -> None:
    response = client.get(
        "/nearest-shelter", params={"latitude": 40.7128, "longitude": -180.1}
    )

    assert response.status_code == 422


def test_no_suitable_shelter_returns_400(monkeypatch) -> None:
    def raise_no_suitable_shelter(latitude: float, longitude: float):
        raise ValueError("no suitable shelter available")

    monkeypatch.setattr(
        shelter_service, "get_nearest_available_shelter", raise_no_suitable_shelter
    )

    response = client.get(
        "/nearest-shelter", params={"latitude": 40.7128, "longitude": -74.0060}
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "no suitable shelter available"}


def test_legacy_shelter_capacity_update_uses_normalized_contract() -> None:
    response = client.post(
        "/shelters/shelter-nyc-01/capacity",
        json={"available_capacity": 100},
    )

    assert response.status_code == 200
    assert response.json()["capacity"] == 300
    assert response.json()["available_capacity"] == 100
    assert response.json()["status"] == "ACCEPTING_EVACUEES"


def test_legacy_shelter_capacity_update_rejects_capacity_over_total() -> None:
    response = client.post(
        "/shelters/shelter-nyc-01/capacity",
        json={"available_capacity": 301},
    )

    assert response.status_code == 422