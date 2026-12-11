"""Trusted local CLI for provisioning and revoking vehicle GPS devices."""

from __future__ import annotations

import argparse

from backend.rescue.models.emergency_vehicle import VehicleStatus, VehicleType
from backend.rescue.services.emergency_vehicle_service import register_vehicle_profile
from backend.rescue.services.vehicle_device_service import (
    register_vehicle_device,
    revoke_vehicle_device,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    register = commands.add_parser("register", help="Provision a device for a vehicle.")
    register.add_argument("--vehicle-id", required=True)
    register.add_argument("--label")

    profile = commands.add_parser(
        "profile", help="Create an explicitly operator-entered vehicle profile."
    )
    profile.add_argument("--vehicle-id", required=True)
    profile.add_argument("--name", required=True)
    profile.add_argument("--registration-number", required=True)
    profile.add_argument("--vehicle-type", required=True, choices=[item.value for item in VehicleType])
    profile.add_argument("--latitude", required=True, type=float)
    profile.add_argument("--longitude", required=True, type=float)
    profile.add_argument("--status", required=True, choices=[item.value for item in VehicleStatus])
    profile.add_argument("--capacity", required=True, type=int)

    revoke = commands.add_parser("revoke", help="Revoke a provisioned device.")
    revoke.add_argument("--device-id", required=True)

    args = parser.parse_args()
    try:
        if args.command == "register":
            device_id, token = register_vehicle_device(args.vehicle_id, args.label)
            print(f"Device ID: {device_id}")
            print(f"Vehicle ID: {args.vehicle_id}")
            print(f"Credential (copy now; shown once): {token}")
        elif args.command == "profile":
            vehicle = register_vehicle_profile(
                vehicle_id=args.vehicle_id,
                name=args.name,
                registration_number=args.registration_number,
                vehicle_type=args.vehicle_type,
                latitude=args.latitude,
                longitude=args.longitude,
                status=args.status,
                capacity=args.capacity,
            )
            print(f"Operator-entered vehicle profile created: {vehicle.vehicle_id}")
            print("Provision a GPS device for this vehicle with the register command.")
        else:
            revoke_vehicle_device(args.device_id)
            print("Vehicle device revoked.")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
