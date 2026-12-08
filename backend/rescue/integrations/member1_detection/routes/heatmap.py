from fastapi import APIRouter, Request

router = APIRouter(tags=["heatmap"])


@router.get("/heatmap")
async def heatmap(request: Request) -> dict:
    incidents = request.app.state.repository.list(500)
    features = []
    for incident in incidents:
        if not (incident.coordinates.lat or incident.coordinates.lng):
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [
                        incident.coordinates.lng,
                        incident.coordinates.lat,
                    ],
                },
                "properties": {
                    "incident_id": incident.incident_id,
                    "confidence": incident.confidence,
                    "risk": incident.confidence,
                    "risk_field_note": "Deprecated alias; this value is model confidence, not risk.",
                    "disaster": incident.disaster,
                    "timestamp": incident.timestamp.isoformat(),
                },
            }
        )
    return {
        "type": "FeatureCollection",
        "features": features,
        "data_status": "local_detection_records",
        "visualization": "individual_points_not_density_heatmap",
    }
