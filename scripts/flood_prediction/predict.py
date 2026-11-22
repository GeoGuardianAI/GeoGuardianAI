from pathlib import Path

import joblib
import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_PATH = PROJECT_ROOT / "models" / "flood_prediction_model.pkl"
FEATURES_PATH = PROJECT_ROOT / "models" / "flood_prediction_features.pkl"

for artifact_path in (MODEL_PATH, FEATURES_PATH):
    if not artifact_path.is_file():
        raise FileNotFoundError(
            f"Required flood prediction artifact not found: {artifact_path}"
        )

model = joblib.load(MODEL_PATH)
feature_names = joblib.load(FEATURES_PATH)


def predict_flood(input_data: dict) -> dict:
    features = np.array(
        [[input_data.get(feature, 0) for feature in feature_names]],
        dtype=float,
    )
    prediction = model.predict(features)[0]
    probability = round(float(model.predict_proba(features)[0][1]), 4)
    risk_score = round(probability * 100)

    if risk_score >= 70:
        risk_level = "HIGH"
    elif risk_score >= 40:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    return {
        "severity": "Severe Flood" if prediction == 1 else "Flood",
        "probability": probability,
        "risk_score": risk_score,
        "risk_level": risk_level,
    }


if __name__ == "__main__":
    sample_input = {
        "Annual Precipitation": 1200,
        "Precipitation of Wettest Month": 250,
        "Drainage Area": 500,
        "Population Density": 100,
    }
    print(predict_flood(sample_input))
