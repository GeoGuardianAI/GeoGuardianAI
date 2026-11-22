from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from scripts.flood_prediction.predict import predict_flood


class FloodPredictionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    T1d: float = Field(allow_inf_nan=False)
    T2d: float = Field(allow_inf_nan=False)
    T3d: float = Field(allow_inf_nan=False)
    T4d: float = Field(allow_inf_nan=False)
    T5d: float = Field(allow_inf_nan=False)
    T6d: float = Field(allow_inf_nan=False)
    T7d: float = Field(allow_inf_nan=False)
    T8d: float = Field(allow_inf_nan=False)
    T9d: float = Field(allow_inf_nan=False)
    T10d: float = Field(allow_inf_nan=False)


router = APIRouter()


@router.post("/predict-flood", tags=["Flood Prediction"])
def predict_flood_endpoint(request: FloodPredictionRequest) -> dict:
    try:
        return predict_flood(request.model_dump())
    except (ValueError, TypeError, RuntimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Flood prediction failed.",
        ) from exc
