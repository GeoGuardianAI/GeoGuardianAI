"""Local provisioning and verification for vehicle GPS devices."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from backend.rescue.models.vehicle_device import VehicleDeviceCredential
from backend.rescue.models.emergency_vehicle import EmergencyVehicle
from backend.rescue.persistence import load_or_seed, load_records, persist_state, transaction
from backend.rescue.services import emergency_vehicle_service

_VEHICLE_DEVICES: list[VehicleDeviceCredential] = load_or_seed(
    "vehicle_devices", [], VehicleDeviceCredential
)
_DEVICE_LOCK = RLock()


def register_vehicle_device(
    vehicle_id: str,
    label: str | None = None,
) -> tuple[str, str]:
    """Create a one-time bearer credential for one existing vehicle."""
    try:
        vehicle = emergency_vehicle_service.get_vehicle(vehicle_id)
    except ValueError as exc:
        raise ValueError("Emergency vehicle not found.") from exc
    if (
        vehicle.data_source == "DEMO_SEED"
        and not emergency_vehicle_service.demo_vehicle_operations_enabled()
    ):
        raise ValueError("Demo vehicle profiles cannot be provisioned in this environment.")
    device_id = uuid4().hex
    secret = secrets.token_urlsafe(32)
    credential = VehicleDeviceCredential(
        device_id=device_id,
        vehicle_id=vehicle_id,
        credential_hash=_hash_secret(secret),
        label=label,
        created_at=datetime.now(timezone.utc),
    )

    with _DEVICE_LOCK:
        with transaction() as connection:
            vehicles = load_records(connection, "vehicles", EmergencyVehicle)
            stored_vehicle = next(
                (vehicle for vehicle in vehicles if vehicle.vehicle_id == vehicle_id),
                None,
            )
            if stored_vehicle is None:
                raise ValueError("Emergency vehicle not found.")
            if (
                stored_vehicle.data_source == "DEMO_SEED"
                and not emergency_vehicle_service.demo_vehicle_operations_enabled()
            ):
                raise ValueError(
                    "Demo vehicle profiles cannot be provisioned in this environment."
                )
            devices = load_records(
                connection, "vehicle_devices", VehicleDeviceCredential
            )
            devices.append(credential)
            persist_state({"vehicle_devices": devices})
        _VEHICLE_DEVICES[:] = devices

    return device_id, f"{device_id}.{secret}"


def get_provisioned_vehicle_ids() -> set[str]:
    """Return vehicle IDs with at least one active device credential."""
    with transaction() as connection:
        devices = load_records(connection, "vehicle_devices", VehicleDeviceCredential)
    return {
        device.vehicle_id
        for device in devices
        if device.revoked_at is None
    }


def authorize_vehicle_device(token: str) -> tuple[str, str]:
    """Return the server-bound vehicle and device IDs for a valid token."""
    device_id, separator, secret = token.partition(".")
    if not separator or not device_id or not secret:
        raise PermissionError("Invalid vehicle device credential.")

    presented_hash = _hash_secret(secret)
    with transaction() as connection:
        devices = load_records(connection, "vehicle_devices", VehicleDeviceCredential)
        device = next((item for item in devices if item.device_id == device_id), None)
        expected_hash = device.credential_hash if device is not None else "0" * 64
        hash_matches = hmac.compare_digest(presented_hash, expected_hash)
        if device is None or device.revoked_at is not None or not hash_matches:
            raise PermissionError("Invalid vehicle device credential.")
        vehicles = load_records(connection, "vehicles", EmergencyVehicle)
        vehicle = next(
            (item for item in vehicles if item.vehicle_id == device.vehicle_id),
            None,
        )
        if vehicle is None or (
            vehicle.data_source == "DEMO_SEED"
            and not emergency_vehicle_service.demo_vehicle_operations_enabled()
        ):
            raise PermissionError("Invalid vehicle device credential.")
        return device.vehicle_id, device.device_id


def revoke_vehicle_device(device_id: str) -> None:
    """Revoke a device credential through the trusted local administration path."""
    with _DEVICE_LOCK:
        with transaction() as connection:
            devices = load_records(
                connection, "vehicle_devices", VehicleDeviceCredential
            )
            device = next((item for item in devices if item.device_id == device_id), None)
            if device is None:
                raise ValueError("Vehicle device not found.")
            if device.revoked_at is None:
                device.revoked_at = datetime.now(timezone.utc)
                persist_state({"vehicle_devices": devices})
        _VEHICLE_DEVICES[:] = devices


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()
