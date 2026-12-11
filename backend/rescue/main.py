import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_project_environment() -> None:
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)


load_project_environment()

from ai.api.chat import router as chat_router
from ai.api.upload import router as document_upload_router
from backend.rescue.integrations.member1_detection.routes import (
    change_detection,
    classification,
    detection,
    heatmap,
    segmentation,
    tracking,
    upload,
)
from backend.rescue.integrations.member1_detection.services.repository import (
    DetectionRepository,
)
from backend.rescue.api.deployment import router as deployment_router
from backend.rescue.api.audit_events import router as audit_events_router
from backend.rescue.api.detection_integration import router as detection_integration_router
from backend.rescue.api.emergency_resources import router as emergency_resources_router
from backend.rescue.api.emergency_vehicles import router as emergency_vehicles_router
from backend.rescue.api.flood_prediction import router as flood_prediction_router
from backend.rescue.api.historical_analytics import (
    router as historical_analytics_router,
)
from backend.rescue.api.hospitals import router as hospitals_router
from backend.rescue.api.missions import router as missions_router
from backend.rescue.api.nearby_facilities import router as nearby_facilities_router
from backend.rescue.api.resources import router as resource_router
from backend.rescue.api.risk_priority import router as risk_priority_router
from backend.rescue.api.routes import router as routes_router
from backend.rescue.api.rescue_teams import router as rescue_teams_router
from backend.rescue.api.shelters import router as shelters_router
from backend.rescue.api.weather import router as weather_router


logger = logging.getLogger(__name__)
DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def cors_origins_from_environment() -> list[str]:
    configured_origins = os.getenv("GEOGUARDIAN_CORS_ORIGINS")
    if configured_origins is None or not configured_origins.strip():
        return list(DEFAULT_CORS_ORIGINS)

    origins = []
    for configured_origin in configured_origins.split(","):
        origin = configured_origin.strip()
        if not origin:
            continue
        if "*" in origin:
            raise RuntimeError(
                "GEOGUARDIAN_CORS_ORIGINS must not contain a wildcard origin."
            )

        parsed_origin = urlsplit(origin)
        try:
            parsed_origin.port
        except ValueError as exc:
            raise RuntimeError(
                "GEOGUARDIAN_CORS_ORIGINS contains an invalid origin."
            ) from exc

        if (
            parsed_origin.scheme not in {"http", "https"}
            or not parsed_origin.hostname
            or parsed_origin.username is not None
            or parsed_origin.password is not None
            or parsed_origin.path not in {"", "/"}
            or parsed_origin.query
            or parsed_origin.fragment
        ):
            raise RuntimeError(
                "GEOGUARDIAN_CORS_ORIGINS must be a comma-separated list of "
                "HTTP(S) origins without paths or credentials."
            )

        origins.append(origin.rstrip("/"))

    if not origins:
        raise RuntimeError(
            "GEOGUARDIAN_CORS_ORIGINS must contain at least one origin."
        )
    return list(dict.fromkeys(origins))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    default_database_path = (
        Path(__file__).resolve().parent / "data" / "detection.sqlite3"
    )
    database_path = Path(
        os.environ.get("GEOGUARDIAN_DETECTION_DATABASE_PATH", default_database_path)
    )
    database_path.parent.mkdir(parents=True, exist_ok=True)
    (database_path.parent / "uploads").mkdir(parents=True, exist_ok=True)

    repository = DetectionRepository(database_path)
    try:
        repository.initialize()
        app.state.repository = repository
        app.state.uploads = {}
        yield
    finally:
        repository.close()


app = FastAPI(
    title="GeoGuardian AI - Resource Management API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins_from_environment(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unexpected_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    logger.exception(
        "Unhandled API exception while processing %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "An unexpected error occurred. Please try again later."},
    )

app.include_router(hospitals_router)
app.include_router(missions_router)
app.include_router(nearby_facilities_router)
app.include_router(audit_events_router)
app.include_router(detection_integration_router)
app.include_router(emergency_vehicles_router)
app.include_router(emergency_resources_router)
app.include_router(flood_prediction_router)
app.include_router(historical_analytics_router)
app.include_router(chat_router)
app.include_router(document_upload_router)
app.include_router(deployment_router)
app.include_router(resource_router)
app.include_router(risk_priority_router)
app.include_router(weather_router)
app.include_router(routes_router)
app.include_router(rescue_teams_router)
app.include_router(shelters_router)
app.include_router(upload.router)
app.include_router(classification.router)
app.include_router(detection.router)
app.include_router(heatmap.router)
app.include_router(segmentation.router)
app.include_router(change_detection.router)
app.include_router(tracking.router)


@app.get("/health", response_model=dict[str, str])
async def health() -> dict[str, str]:
    """Health check endpoint for the resource-management service."""
    return {
        "status": "ok",
        "service": "resource-management",
        "health_scope": "process_liveness_only",
    }