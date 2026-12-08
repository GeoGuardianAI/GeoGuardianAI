from fastapi import APIRouter, HTTPException, Request
from ..models.schemas import AnalysisRequest
from ..services.assets import upload_path
from ..services.raster_service import RasterService
from ..services.sam_service import (
    SamService,
    SamServiceResponseError,
    SamServiceTimeoutError,
    SamServiceUnavailableError,
)

router = APIRouter(tags=["segmentation"])


@router.post("/segment")
async def segment(payload: AnalysisRequest, request: Request) -> dict:
    try:
        image_path = upload_path(request, payload.asset_id)
        image = RasterService().read(image_path)
        return await SamService().segment(image)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Invalid image or segmentation input.",
        ) from exc
    except SamServiceUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="Segmentation service is unavailable.",
        ) from exc
    except SamServiceTimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail="Segmentation service timed out.",
        ) from exc
    except SamServiceResponseError as exc:
        raise HTTPException(
            status_code=502,
            detail="Segmentation service returned an invalid response.",
        ) from exc
