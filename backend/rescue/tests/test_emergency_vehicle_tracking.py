"""Focused tests for emergency vehicle tracking endpoints."""

import hashlib
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from backend.rescue.main import app
from backend.rescue.models.emergency_vehicle import EmergencyVehicle, VehicleStatus
from backend.rescue.persistence import load_records, transaction
from backend.rescue.services import emergency_vehicle_service, vehicle_device_service


client = TestClient(app)


def _register_device(vehicle_id: str = "ambulance-blr-01") -> tuple[str, str]:
    return vehicle_device_service.register_vehicle_device(vehicle_id, "test device")


def _location_payload(**overrides) -> dict[str, object]:
    payload: dict[str, object] = {
        "latitude": 12.9352,
        "longitude": 77.6245,
        "accuracy_m": 12.5,
        "recorded_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
    }
    payload.update(overrides)
    return payload


@pytest.fixture(autouse=True)
def restore_vehicle_registry():
    original = [vehicle.model_copy(deep=True) for vehicle in emergency_vehicle_service._VEHICLES]
    yield
    emergency_vehicle_service._VEHICLES = original


def test_vehicle_model_requires_valid_id_and_status() -> None:
    with pytest.raises(ValidationError):
        EmergencyVehicle(vehicle_id="", latitude=12.9, longitude=77.6, status="AVAILABLE")

    with pytest.raises(ValidationError):
        EmergencyVehicle(vehicle_id="vehicle-1", latitude=12.9, longitude=77.6, status="INVALID")


def test_vehicle_record_without_a_sharing_state_remains_unknown() -> None:
    legacy_record = emergency_vehicle_service._VEHICLES[0].model_dump(
        exclude={"gps_sharing_state"}
    )

    vehicle = EmergencyVehicle.model_validate(legacy_record)

    assert vehicle.gps_sharing_state is None


def test_get_vehicles_returns_all_vehicle_fields() -> None:
    response = client.get("/vehicles")

    assert response.status_code == 200
    assert len(response.json()) == len(emergency_vehicle_service._VEHICLES)
    assert set(response.json()[0]) >= {
        "vehicle_id",
        "name",
        "vehicle_type",
        "latitude",
        "longitude",
        "status",
        "current_mission_id",
        "location_accuracy_m",
        "location_recorded_at",
        "location_received_at",
    }


def test_get_available_vehicles_returns_only_available_vehicles() -> None:
    response = client.get("/available-vehicles")

    assert response.status_code == 200
    assert response.json()
    assert all(vehicle["status"] == "AVAILABLE" for vehicle in response.json())


def test_location_update_changes_vehicle_coordinates() -> None:
    _, credential = _register_device()
    payload = _location_payload()
    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=payload,
    )

    assert response.status_code == 200
    assert response.json()["latitude"] == 12.9352
    assert response.json()["longitude"] == 77.6245
    assert response.json()["location_accuracy_m"] == 12.5
    assert response.json()["gps_sharing_state"] == "SHARING"
    response_recorded_at = datetime.fromisoformat(
        response.json()["location_recorded_at"].replace("Z", "+00:00")
    )
    requested_recorded_at = datetime.fromisoformat(payload["recorded_at"])
    assert response_recorded_at == requested_recorded_at
    assert response.json()["location_received_at"] is not None
    registry = client.get("/vehicles").json()
    updated = next(item for item in registry if item["vehicle_id"] == "ambulance-blr-01")
    assert updated["location_received_at"] == response.json()["location_received_at"]
    assert datetime.fromisoformat(
        updated["location_recorded_at"].replace("Z", "+00:00")
    ) == requested_recorded_at
    audit = client.get(
        "/audit-events", params={"event_type": "VEHICLE_LOCATION_CHANGED"}
    ).json()["items"][0]
    assert audit["actor"].startswith("vehicle-device:")
    assert audit["summary"]["device_recorded_at"] == payload["recorded_at"]
    assert "server_received_at" in audit["summary"]


def test_location_update_rejects_invalid_coordinates() -> None:
    _, credential = _register_device()
    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(latitude=91),
    )

    assert response.status_code == 422


def test_vehicle_device_credential_is_bound_to_its_registered_vehicle() -> None:
    device_id, credential = _register_device("ambulance-blr-01")
    before = next(
        vehicle for vehicle in client.get("/vehicles").json()
        if vehicle["vehicle_id"] == "firetruck-la-01"
    )

    response = client.post(
        "/vehicles/firetruck-la-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(),
    )

    assert response.status_code == 403
    after = next(
        vehicle for vehicle in client.get("/vehicles").json()
        if vehicle["vehicle_id"] == "firetruck-la-01"
    )
    assert after["latitude"] == before["latitude"]
    assert after["longitude"] == before["longitude"]
    stored = next(
        item
        for item in vehicle_device_service._VEHICLE_DEVICES
        if item.device_id == device_id
    )
    raw_secret = credential.split(".", maxsplit=1)[1]
    assert stored.credential_hash == hashlib.sha256(raw_secret.encode()).hexdigest()
    assert raw_secret not in stored.model_dump_json()


def test_location_update_requires_a_valid_device_credential() -> None:
    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        json=_location_payload(),
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_authenticated_device_lookup_returns_only_its_bound_vehicle() -> None:
    _, credential = _register_device("ambulance-blr-01")

    response = client.get(
        "/vehicles/device",
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200
    assert response.json() == {"vehicle_id": "ambulance-blr-01"}


def test_authenticated_device_lookup_rejects_missing_credentials() -> None:
    response = client.get("/vehicles/device")

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Valid vehicle device credentials are required."
    }


def test_authenticated_stop_records_event_once_and_preserves_last_location() -> None:
    vehicle_id = "ambulance-mia-02"
    device_id, credential = _register_device(vehicle_id)
    location_response = client.post(
        f"/vehicles/{vehicle_id}/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(),
    )
    assert location_response.status_code == 200
    last_location = {
        key: location_response.json()[key]
        for key in (
            "latitude",
            "longitude",
            "location_accuracy_m",
            "location_recorded_at",
            "location_received_at",
            "status",
            "assigned_mission_id",
            "current_mission_id",
        )
    }

    stop_url = "/vehicles/device/sharing/stop"
    first_stop = client.post(
        stop_url,
        headers={"Authorization": f"Bearer {credential}"},
    )
    second_stop = client.post(
        stop_url,
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert first_stop.status_code == 200
    assert first_stop.json()["gps_sharing_state"] == "STOPPED"
    assert second_stop.status_code == 200
    assert second_stop.json()["gps_sharing_state"] == "STOPPED"
    assert {key: first_stop.json()[key] for key in last_location} == last_location
    with transaction() as connection:
        stored_vehicles = load_records(connection, "vehicles", EmergencyVehicle)
    stored_vehicle = next(item for item in stored_vehicles if item.vehicle_id == vehicle_id)
    assert stored_vehicle.gps_sharing_state.value == "STOPPED"
    assert stored_vehicle.latitude == last_location["latitude"]
    assert stored_vehicle.longitude == last_location["longitude"]

    events = client.get(
        "/audit-events",
        params={"event_type": "VEHICLE_GPS_SHARING_STOPPED"},
    ).json()
    assert events["total"] == 1
    assert events["items"][0]["vehicle_id"] == vehicle_id
    assert events["items"][0]["actor"] == f"vehicle-device:{device_id}"
    assert events["items"][0]["summary"] == {
        "gps_sharing_state_before": "SHARING",
        "gps_sharing_state_after": "STOPPED",
    }


def test_stop_endpoint_uses_authenticated_vehicle_not_client_supplied_ids() -> None:
    device_a_id, credential_a = _register_device("ambulance-blr-01")
    _, credential_b = _register_device("firetruck-la-01")
    for vehicle_id, credential in (
        ("ambulance-blr-01", credential_a),
        ("firetruck-la-01", credential_b),
    ):
        response = client.post(
            f"/vehicles/{vehicle_id}/location",
            headers={"Authorization": f"Bearer {credential}"},
            json=_location_payload(),
        )
        assert response.status_code == 200

    response = client.post(
        "/vehicles/device/sharing/stop",
        headers={"Authorization": f"Bearer {credential_a}"},
        json={
            "vehicle_id": "firetruck-la-01",
            "device_id": "another-device",
        },
    )

    assert response.status_code == 200
    assert response.json()["vehicle_id"] == "ambulance-blr-01"
    registry = {
        vehicle["vehicle_id"]: vehicle
        for vehicle in client.get("/vehicles").json()
    }
    assert registry["ambulance-blr-01"]["gps_sharing_state"] == "STOPPED"
    assert registry["firetruck-la-01"]["gps_sharing_state"] == "SHARING"
    events = client.get(
        "/audit-events",
        params={"event_type": "VEHICLE_GPS_SHARING_STOPPED"},
    ).json()["items"]
    assert len(events) == 1
    assert events[0]["actor"] == f"vehicle-device:{device_a_id}"


def test_stop_endpoint_rejects_missing_or_revoked_credentials() -> None:
    response = client.post("/vehicles/device/sharing/stop")
    assert response.status_code == 401

    device_id, credential = _register_device()
    vehicle_device_service.revoke_vehicle_device(device_id)
    revoked_response = client.post(
        "/vehicles/device/sharing/stop",
        headers={"Authorization": f"Bearer {credential}"},
    )
    assert revoked_response.status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"recorded_at": "not-a-timestamp"},
        {"recorded_at": "2025-01-01T10:00:00"},
        {"accuracy_m": 1000.1},
        {"accuracy_m": -1},
    ],
)
def test_location_update_rejects_invalid_timestamp_or_accuracy(overrides) -> None:
    _, credential = _register_device()

    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(**overrides),
    )

    assert response.status_code == 422


def test_location_update_rejects_a_far_future_device_timestamp() -> None:
    _, credential = _register_device()
    future_timestamp = (datetime.now(timezone.utc) + timedelta(minutes=6)).isoformat()

    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(recorded_at=future_timestamp),
    )

    assert response.status_code == 422


def test_location_update_rejects_client_vehicle_and_mission_ids() -> None:
    _, credential = _register_device()

    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(vehicle_id="firetruck-la-01", mission_id="mission-1"),
    )

    assert response.status_code == 422


def test_revoked_vehicle_device_cannot_submit_location() -> None:
    device_id, credential = _register_device()
    vehicle_device_service.revoke_vehicle_device(device_id)

    response = client.post(
        "/vehicles/ambulance-blr-01/location",
        headers={"Authorization": f"Bearer {credential}"},
        json=_location_payload(),
    )

    assert response.status_code == 401


def test_internal_location_service_keeps_its_existing_positional_call() -> None:
    vehicle = emergency_vehicle_service.update_vehicle_location(
        "ambulance-blr-01", 12.9, 77.6
    )

    assert vehicle.latitude == 12.9
    assert vehicle.longitude == 77.6
    assert vehicle.location_received_at is not None
    assert vehicle.gps_sharing_state.value == "SHARING"


def test_status_update_changes_vehicle_status() -> None:
    response = client.post(
        "/vehicles/ambulance-blr-01/status",
        json={"status": "IN_TRANSIT"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "IN_TRANSIT"


def test_status_update_cannot_override_active_mission_assignment() -> None:
    mission_response = client.post(
        "/mission",
        json={
            "team_id": "rescue-ny-01",
            "disaster_id": "vehicle-status-test",
            "destination_latitude": 40.7128,
            "destination_longitude": -74.0060,
            "vehicle_id": "ambulance-blr-01",
        },
    )
    assert mission_response.status_code == 201

    response = client.post(
        "/vehicles/ambulance-blr-01/status",
        json={"status": "AVAILABLE"},
    )

    assert response.status_code == 422
    assert client.get("/vehicles").json()[0]["status"] == "ASSIGNED"


def test_status_update_rejects_invalid_status() -> None:
    response = client.post(
        "/vehicles/ambulance-blr-01/status",
        json={"status": "FLYING"},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("path", [
    "/vehicles/missing-vehicle/location",
    "/vehicles/missing-vehicle/status",
])
def test_updates_return_404_for_unknown_vehicle(path: str) -> None:
    payload = (
        _location_payload()
        if path.endswith("location")
        else {"status": VehicleStatus.AVAILABLE.value}
    )

    response = client.post(path, json=payload)

    assert response.status_code == 404
