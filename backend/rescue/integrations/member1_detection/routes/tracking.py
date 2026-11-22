import logging

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from ..models.schemas import TrackRequest
from ..services.assets import upload_path
from ..services.bytetrack_service import ByteTrackService
from ..services.yolo_service import YoloInferenceError, YoloModelError

router = APIRouter(tags=["tracking"])
logger = logging.getLogger(__name__)


@router.post("/track")
async def track(payload: TrackRequest, request: Request) -> dict:
    try:
        video_path = upload_path(request, payload.asset_id)
        return await run_in_threadpool(
            ByteTrackService().track,
            video_path,
            max_frames=payload.max_frames,
        )
    except HTTPException:
        raise
    except YoloModelError as exc:
        logger.warning("YOLO model is unavailable for video tracking")
        raise HTTPException(
            status_code=503,
            detail="Video tracking model is unavailable or not configured.",
        ) from exc
    except YoloInferenceError as exc:
        logger.error("YOLO inference failed for video tracking")
        raise HTTPException(
            status_code=500,
            detail="Video tracking could not be completed.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Invalid video or tracking input.",
        ) from exc
    except Exception as exc:
        logger.exception("Unexpected error while processing video tracking request")
        raise HTTPException(
            status_code=500,
            detail="Video tracking could not be completed.",
        ) from exc
