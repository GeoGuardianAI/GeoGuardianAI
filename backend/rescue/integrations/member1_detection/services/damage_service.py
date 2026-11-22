from datetime import datetime, timezone
from uuid import uuid4
from ..models.schemas import Coordinates, DetectedObject, Incident


_FLOOD_LABELS = {"flood", "flooding", "water"}
_FIRE_LABELS = {"fire", "smoke", "wildfire"}
_DAMAGE_LABELS = {
    "damage",
    "damaged",
    "infrastructure damage",
    "damaged building",
    "building damage",
    "damaged road",
    "road damage",
    "damaged bridge",
    "bridge damage",
}
_DAMAGED_BUILDING_LABELS = {"damaged building", "building damage"}


class DamageAssessmentService:
    def assess(self, objects: list[DetectedObject], coords: Coordinates | None, location: str | None) -> Incident:
        labels = [
            item.class_name.casefold().replace("_", " ").replace("-", " ").strip()
            for item in objects
        ]
        flood_objects = [
            item for item, label in zip(objects, labels) if label in _FLOOD_LABELS
        ]
        fire_objects = [
            item for item, label in zip(objects, labels) if label in _FIRE_LABELS
        ]
        damage_objects = [
            item for item, label in zip(objects, labels) if label in _DAMAGE_LABELS
        ]

        if flood_objects:
            disaster = "Flood"
            evidence = flood_objects
        elif fire_objects:
            disaster = "Fire"
            evidence = fire_objects
        elif damage_objects:
            disaster = "Infrastructure damage"
            evidence = damage_objects
        else:
            disaster = "Unclassified objects detected"
            evidence = []

        damaged_buildings = sum(
            label in _DAMAGED_BUILDING_LABELS for label in labels
        )
        return Incident(
            incident_id=f"INC-{uuid4().hex[:10].upper()}",
            disaster=disaster,
            location=location,
            confidence=max((item.confidence for item in evidence), default=0.0),
            affected_area_sqkm=0.0,
            damaged_buildings=damaged_buildings,
            detected_objects=objects,
            coordinates=coords or Coordinates(lat=0, lng=0),
            timestamp=datetime.now(timezone.utc),
        )
