FLOOD_PREDICTION_UNAVAILABLE_DETAIL = (
    "Flood prediction is temporarily unavailable because the original model "
    "preprocessing and feature contract have not been verified."
)


class FloodPredictionUnavailable(RuntimeError):
    """Raised until the original flood model input pipeline is verified."""


def predict_flood(input_data: dict) -> dict:
    raise FloodPredictionUnavailable(FLOOD_PREDICTION_UNAVAILABLE_DETAIL)


if __name__ == "__main__":
    raise SystemExit(FLOOD_PREDICTION_UNAVAILABLE_DETAIL)
