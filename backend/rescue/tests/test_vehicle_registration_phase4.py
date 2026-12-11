"""Phase 4 regression tests for separating demo and registered vehicles."""

import pytest
from fastapi.testclient import TestClient

from backend.rescue.main import app
from backend.rescue.models.emergency_vehicle import VehicleStatus, VehicleType
from backend.rescue.services import emergency_vehicle_service
from backend.rescue.services.mission_service import create_mission
from backend.rescue.services.vehicle_device_service import (
    authorize_vehicle_device,
    register_vehicle_device,
    revoke_vehicle_device,
)

client = TestClient(app)


def _create_profile(vehicle_id: str = "operator-vehicle-phase4"):
    return emergency_vehicle_service.register_vehicle_profile(
        vehicle_id=vehicle_id,
        name="Operator-entered response vehicle",
        registration_number=f"TEST-{vehicle_id}",
        vehicle_type=VehicleType.AMBULANCE,
        latitude=12.9716,
        longitude=77.5946,
        status=VehicleStatus.AVAILABLE,
        capacity=4,
    )


def test_seeded_vehicles_remain_but_fail_closed_for_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")

    vehicles = emergency_vehicle_service.get_vehicles()
    assert len([item for item in vehicles if item.data_source == "DEMO_SEED"]) == 6
    assert all(
        not emergency_vehicle_service.is_vehicle_eligible_for_response(item, set())
        for item in vehicles
        if item.data_source == "DEMO_SEED"
    )
    assert emergency_vehicle_service.get_available_vehicles() == []


def test_operator_profile_requires_explicit_fields_and_active_device_for_eligibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")
    vehicle = _create_profile()

    assert vehicle.data_source == "OPERATOR_REGISTERED"
    assert not emergency_vehicle_service.is_vehicle_eligible_for_response(vehicle, set())
    device_id, token = register_vehicle_device(vehicle.vehicle_id, label="field device")
    assert token
    assert emergency_vehicle_service.is_vehicle_eligible_for_response(vehicle)
    assert emergency_vehicle_service.get_available_vehicles() == [vehicle]

    revoke_vehicle_device(device_id)
    assert not emergency_vehicle_service.is_vehicle_eligible_for_response(vehicle)
    assert emergency_vehicle_service.get_available_vehicles() == []


def test_profile_creation_rejects_duplicate_vehicle_id() -> None:
    _create_profile()

    with pytest.raises(ValueError, match="ID already exists"):
        _create_profile()


def test_unprovisioned_vehicle_is_not_returned_by_registry_assignment_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")
    _create_profile()

    response = client.get("/vehicles")
    profile = next(
        item
        for item in response.json()
        if item["vehicle_id"] == "operator-vehicle-phase4"
    )

    assert response.status_code == 200
    assert profile["data_source"] == "OPERATOR_REGISTERED"
    assert profile["device_provisioned"] is False
    assert profile["eligible_for_response"] is False
    assert client.get("/available-vehicles").json() == []


def test_mission_assignment_rejects_demo_vehicle_when_override_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")

    with pytest.raises(ValueError, match="not provisioned for operational response"):
        create_mission(
            team_id="rescue-ny-01",
            disaster_id="phase4-test",
            destination_latitude=40.7128,
            destination_longitude=-74.0060,
            vehicle_id="ambulance-blr-01",
        )


def test_demo_vehicles_cannot_be_provisioned_or_authorized_when_override_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")

    with pytest.raises(ValueError, match="cannot be provisioned"):
        register_vehicle_device("ambulance-blr-01")

    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "true")
    _, token = register_vehicle_device("ambulance-blr-01")
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")

    with pytest.raises(PermissionError, match="Invalid vehicle device credential"):
        authorize_vehicle_device(token)


def test_provisioned_operator_vehicle_can_be_assigned_to_existing_mission_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOGUARDIAN_ENABLE_DEMO_VEHICLE_OPERATIONS", "false")
    vehicle = _create_profile()
    register_vehicle_device(vehicle.vehicle_id)

    mission = create_mission(
        team_id="rescue-ny-01",
        disaster_id="phase4-test",
        destination_latitude=40.7128,
        destination_longitude=-74.0060,
        vehicle_id=vehicle.vehicle_id,
    )

    assert mission.vehicle_id == vehicle.vehicle_id
    assert emergency_vehicle_service.get_vehicle(vehicle.vehicle_id).assigned_mission_id == mission.mission_id
