import logging
from fastapi import APIRouter, HTTPException, Request
from ..models.schemas import AnalysisRequest, Incident
from ..services.assets import upload_path
from ..services.damage_service import DamageAssessmentService
from ..services.raster_service import RasterService
from ..services.yolo_service import (
    YoloInferenceError,
    YoloModelError,
    YoloService,
)
router = APIRouter(tags=["detection"]); logger = logging.getLogger(__name__)
yolo_service = YoloService()

@router.post("/detect", response_model=Incident)
async def detect(payload: AnalysisRequest, request: Request) -> Incident:
    try:
        image = RasterService().preprocess(RasterService().read(upload_path(request, payload.asset_id)))
        detected_objects = yolo_service.detect(image)
        incident = DamageAssessmentService().assess(detected_objects, payload.coordinates, payload.location)
        request.app.state.repository.save(incident)
        return incident
    except HTTPException:
        raise
    except YoloModelError as exc:
        logger.warning("YOLO model is unavailable for detection")
        raise HTTPException(
            status_code=503,
            detail="Object detection model is unavailable or not configured.",
        ) from exc
    except YoloInferenceError as exc:
        logger.error("YOLO inference failed for detection request")
        raise HTTPException(
            status_code=500,
            detail="Object detection could not be completed.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Invalid image or detection input.",
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error while processing detection request")
        raise HTTPException(
            status_code=500,
            detail="Object detection could not be completed.",
        ) from exc

@router.get("/detections", response_model=list[Incident])
async def detections(request: Request, limit: int = 100) -> list[Incident]:
    return request.app.state.repository.list(min(max(limit, 1), 500))
