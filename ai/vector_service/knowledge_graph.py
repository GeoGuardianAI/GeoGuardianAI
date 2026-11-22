import math
from copy import deepcopy
from typing import Any, Dict, List


class DisasterKnowledgeGraph:
    """In-memory graph; operational data must be loaded from verified sources."""

    def __init__(self):
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.edges: List[Dict[str, str]] = []
        self.initialize_graph()

    def initialize_graph(self):
        """Initialize an empty graph; callers may then add verified data."""
        self.nodes = {}
        self.edges = []

    @staticmethod
    def _validated_text(value: Any, field: str, max_length: int) -> str:
        if not isinstance(value, str):
            raise ValueError(f"{field} must be a non-empty string.")
        value = value.strip()
        if (
            not value
            or len(value) > max_length
            or any(ord(character) < 32 for character in value)
        ):
            raise ValueError(f"{field} must be a non-empty string of at most {max_length} characters.")
        return value

    @classmethod
    def _validate_property_value(cls, value: Any, field: str, depth: int = 0):
        if depth > 20:
            raise ValueError(f"{field} exceeds the maximum nesting depth.")
        if value is None or isinstance(value, (str, bool, int)):
            return
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"{field} must contain only finite numbers.")
            return
        if isinstance(value, list):
            for item in value:
                cls._validate_property_value(item, field, depth + 1)
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str) or not key.strip():
                    raise ValueError(f"{field} keys must be non-empty strings.")
                cls._validate_property_value(item, field, depth + 1)
            return
        raise ValueError(f"{field} must contain only JSON-compatible values.")

    @classmethod
    def _validated_properties(cls, properties: Any) -> Dict[str, Any]:
        if not isinstance(properties, dict):
            raise ValueError("properties must be a dictionary.")
        cls._validate_property_value(properties, "properties")
        return deepcopy(properties)

    def add_node(self, node_id: str, label: str, properties: Dict[str, Any]):
        node_id = self._validated_text(node_id, "node_id", 256)
        label = self._validated_text(label, "label", 256)
        safe_properties = self._validated_properties(properties)
        self.nodes[node_id] = {
            "id": node_id,
            "label": label,
            "properties": safe_properties,
        }

    def add_edge(self, source: str, target: str, rel_type: str):
        source = self._validated_text(source, "source", 256)
        target = self._validated_text(target, "target", 256)
        rel_type = self._validated_text(rel_type, "rel_type", 128)
        if source not in self.nodes:
            raise ValueError(f"source node does not exist: {source}")
        if target not in self.nodes:
            raise ValueError(f"target node does not exist: {target}")

        edge = {"source": source, "target": target, "type": rel_type}
        if edge not in self.edges:
            self.edges.append(edge)

    def get_graph_data(self) -> Dict[str, Any]:
        """Return a detached, JSON-compatible snapshot for rendering."""
        nodes_list = []
        for node_id, node_data in self.nodes.items():
            properties = node_data["properties"]
            node = {
                "id": node_id,
                "label": properties.get("name", node_id),
                "type": node_data["label"],
                "details": deepcopy(properties),
            }
            if "status" in properties:
                node["status"] = deepcopy(properties["status"])
            nodes_list.append(node)

        return {"nodes": nodes_list, "edges": deepcopy(self.edges)}

    def query_relationships(self, entity_name: str) -> List[Dict[str, Any]]:
        """Return relationships for the first case-insensitive name match."""
        if not isinstance(entity_name, str) or not entity_name.strip():
            return []
        query = entity_name.strip().casefold()
        target_node_id = None
        for node_id, node_data in self.nodes.items():
            name = node_data["properties"].get("name")
            if isinstance(name, str) and query in name.casefold():
                target_node_id = node_id
                break

        if target_node_id is None:
            return []

        results = []
        for edge in self.edges:
            if edge["source"] == target_node_id:
                target_data = self.nodes[edge["target"]]
                results.append({
                    "relationship": edge["type"],
                    "direction": "out",
                    "target_type": target_data["label"],
                    "target_name": target_data["properties"].get(
                        "name", edge["target"]
                    ),
                })
            elif edge["target"] == target_node_id:
                source_data = self.nodes[edge["source"]]
                results.append({
                    "relationship": edge["type"],
                    "direction": "in",
                    "source_type": source_data["label"],
                    "source_name": source_data["properties"].get(
                        "name", edge["source"]
                    ),
                })
        return results

    def path_find_safe_hospital(
        self, starting_location: str
    ) -> List[Dict[str, Any]]:
        """Return only hospitals with explicitly verified active status and location.

        Hospital properties must include ``status="Active"``,
        ``status_verified=True``, and a ``location`` matching the requested
        location case-insensitively. This filter is not a substitute for
        validating the source or freshness of operational data.
        """
        if not isinstance(starting_location, str) or not starting_location.strip():
            return []
        location = starting_location.strip().casefold()
        safe_hospitals = []
        for node_data in self.nodes.values():
            properties = node_data["properties"]
            hospital_location = properties.get("location")
            if (
                node_data["label"].casefold() == "hospital"
                and isinstance(properties.get("status"), str)
                and properties["status"].strip().casefold() == "active"
                and properties.get("status_verified") is True
                and isinstance(hospital_location, str)
                and hospital_location.strip().casefold() == location
            ):
                safe_hospitals.append({
                    "hospital": deepcopy(properties.get("name")),
                    "status": deepcopy(properties["status"]),
                    "details": deepcopy(properties),
                })
        return safe_hospitals
