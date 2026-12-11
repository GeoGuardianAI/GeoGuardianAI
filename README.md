# GeoGuardianAI

GeoGuardianAI is a geospatial disaster-response prototype that brings together
image analysis, emergency resource and mission workflows, nearby facility
search, consent-based vehicle GPS tracking, document retrieval, weather data,
and historical flood analytics.

It is a decision-support and demonstration application, **not** a live
emergency dispatch system. Seeded and operator-entered records are not
independently verified; model output is not proof of a disaster; and the
application does not provide a validated future flood forecast.

## Problem statement

Disaster response involves information from multiple sources: observations,
maps, facilities, emergency teams, vehicles, supplies, and historical or
weather data. This project provides one prototype dashboard for exploring
those workflows and demonstrates how geospatial search, local analysis, and
resource-management APIs can be integrated.

The project does not replace verified emergency services, official warnings,
field assessment, or human operational decisions.

## Project objectives

- Present mapped facility, vehicle, mission, and resource information in one
  React dashboard.
- Demonstrate authenticated device GPS telemetry and auditable sharing state.
- Support local image/video analysis and reviewable mission handoff.
- Explore document-grounded assistance and historical data summaries.
- Keep demo data, estimates, external-provider results, and unavailable
  features clearly distinguished.

## Key features and implementation status

| Area | Current implementation | Status and important qualification |
|---|---|---|
| Nearby facilities | Geoapify search for hospitals, clinics, and shelters, shown in the existing Leaflet map and facility panel | Implemented; requires a Geoapify key and network access. Provider names are preserved unless a verified English value is available. |
| Vehicle GPS | Device-specific bearer credentials, browser consent, GPS updates, explicit stop state, audit events, and dashboard polling | Implemented. Browser tracking requires an active page and is not reliable in the background. |
| Emergency resources | Vehicle, team, hospital, shelter, mission, inventory, and allocation APIs | Implemented as local workflows. Seeded records and operator-entered availability are not verified real-world resources. |
| Detection and review | Local image detection/classification, persisted detections, and a review/confirmation path into mission workflows | Implemented as a prototype. Predictions need human review and do not establish that an emergency is real. |
| Video tracking | YOLO detections combined with ByteTrack | Experimental prototype; not validated for operational disaster tracking. |
| Change detection | OpenCV image-difference baseline behind the ChangeFormer-compatible interface | Implemented baseline; it is not the ChangeFormer model. |
| Segmentation | HTTP call to a separately hosted SAM2-compatible service | Integration point only; the service and weights are not bundled. |
| Weather | Current conditions and forecasts from Open-Meteo | External model estimates, not official warnings or local sensor observations. |
| Historical flood analytics | Read-only summaries from the bundled INDOFLOODS v1.0 files | Implemented historical analysis, not live forecasting. |
| Document assistant | TXT/text-PDF ingestion, retrieval, document status, and evidence-scoped answers | Implemented with a local JSON default store. Scanned-PDF OCR is unavailable. |
| Flood prediction | API contract is present | Unavailable: the endpoint returns HTTP 503 because the original preprocessing and feature contract is unverified. |

### Project objectives versus future work

The current application demonstrates integration and review workflows. Future
work may include verified operational data sources, validated disaster
models, road-network routing, authenticated operator accounts, production
deployment, and a verified flood-prediction pipeline. These are **not**
implemented or promised by the current repository.

## System architecture

```mermaid
flowchart LR
    Browser["React 19 + Vite dashboard<br/>Leaflet map and browser GPS consent"]
    API["FastAPI application<br/>REST endpoints"]
    OpsDB[("SQLite<br/>missions, resources, vehicles, devices, audit")]
    DetectDB[("SQLite<br/>detection history")]
    JSON[("Local JSON<br/>document status and default vector index")]
    Chroma[("Optional ChromaDB<br/>explicit validated migration only")]
    Models["Local model code and checkpoints<br/>YOLO, image classifier, OpenCV baseline"]
    Geo["Geoapify Places API"]
    Weather["Open-Meteo API"]
    LLM["Optional Ollama or Gemini<br/>local knowledge fallback"]
    SAM["Separately hosted SAM2-compatible HTTP service"]
    Data["Bundled INDOFLOODS CSV data"]

    Browser -->|"HTTP JSON; device endpoints use bearer auth"| API
    API --> OpsDB
    API --> DetectDB
    API --> JSON
    API -. "only after explicit opt-in and validated migration" .-> Chroma
    API --> Models
    API --> Geo
    API --> Weather
    API -. optional .-> LLM
    API -. optional .-> SAM
    API --> Data
```

The backend entry point is `backend.rescue.main:app`. It registers the
rescue/resource, vehicle, facility, weather, historical analytics, document
assistant, and detection routers in one FastAPI process. The browser uses REST
requests; vehicle locations are refreshed by polling, not by Socket.IO or a
WebSocket service.

## Technology stack

- **Frontend:** React 19, Vite, Leaflet, React-Leaflet, and plain CSS.
- **Backend:** Python, FastAPI, Pydantic, Uvicorn, and SQLite.
- **Detection and data:** Ultralytics YOLO, PyTorch-based image classification,
  OpenCV, ByteTrack integration, NumPy, pandas, and scikit-learn.
- **Document retrieval:** local JSON vector storage by default; optional
  ChromaDB and Sentence Transformers support behind explicit configuration.
- **External integrations:** Geoapify Places, Open-Meteo, optional Ollama or
  Gemini generation, and an optional separately hosted SAM2-compatible
  service.
- **Tests:** pytest for backend tests and Node's built-in test runner for
  frontend helper/component tests.

## Project directory structure

```text
GeoGuardianAI/
├── ai/
│   ├── agents/                    # Document and report agents
│   ├── api/                       # Chat, upload, document, and speech APIs
│   ├── document_service/          # Document status and processing helpers
│   ├── embedding_service/         # Hash compatibility and BGE embeddings
│   ├── evaluation/                # RAG evaluation helpers
│   ├── guardrails/                # Input checks
│   ├── llm_service/               # Ollama, Gemini, and grounded answers
│   ├── cache/                     # In-process query cache
│   ├── memory_service/            # In-process conversation memory
│   ├── orchestrator/              # Retrieval and assistant orchestration
│   ├── report_service/            # Situation-report templates
│   ├── retrieval_service/         # Retrieval, context, ranking, evaluation
│   ├── reasoning.py               # Local reasoning helpers
│   ├── speech_service/            # Speech transcription integration
│   ├── translation_service/       # Limited phrase translation
│   └── vector_service/            # Default JSON index and optional Chroma
├── backend/
│   ├── requirements.txt
│   └── rescue/
│       ├── main.py                # FastAPI app, environment, router setup
│       ├── api/                   # Resource, mission, vehicle, weather, etc.
│       ├── integrations/
│       │   └── member1_detection/
│       │       ├── routes/        # Upload, detect, classify, track, etc.
│       │       ├── services/      # Detection, models, and SQLite repository
│       │       └── models/
│       ├── models/                # Pydantic request/response and domain models
│       ├── services/              # Business logic and provider clients
│       ├── tests/                 # Backend pytest suite
│       ├── README.md              # Backend integration and operations notes
│       ├── persistence.py         # SQLite operational persistence
│       └── vehicle_device_admin.py # Trusted local vehicle/device CLI
├── datasets/
│   └── source_data/indofloods_v1.0/ # Historical source dataset
├── deployment/                    # Placeholder only; no deployment config
├── docs/                           # Synthetic demonstration text
├── evaluation/
│   ├── datasets/                   # Synthetic RAG evaluation inputs
│   └── results/                    # Checked-in evaluation outputs
├── database/                       # Generated local document stores; ignored
├── frontend/
│   ├── src/                       # React app, panels, map, styles, tests
│   ├── package.json
│   ├── package-lock.json
│   ├── README.md
│   └── vite.config.js
├── models/
│   ├── yolo/                      # Generic YOLO checkpoint
│   ├── disaster_classifier/       # Image-classifier checkpoint
│   └── flood_prediction_model.pkl # Not used by the unavailable API
├── scripts/
│   ├── download_embedding_model.py
│   ├── evaluate_phase10_safety.py
│   ├── evaluate_rag.py
│   ├── flood_prediction/predict.py
│   ├── migrate_json_to_chroma.py
│   ├── predict_disaster_classifier.py
│   └── rag_evaluation.py
├── docker-compose.yml             # Empty placeholder; not a runnable deployment
├── geoguardian_basketball_tracking_test.mp4 # Tracked integration test asset
├── video_tracking_integration_test.mp4      # Tracked integration test asset
├── yolo11n.pt                     # Tracked root-level model asset
├── .env.example                   # Geoapify key placeholder only
├── .gitignore
├── pytest.ini
├── LICENSE
└── README.md
```

Runtime SQLite databases, document JSON files, uploads, and model caches are
created locally and are not part of this source tree. Exact locations can be
overridden with the environment variables described below.

## Module guide

### Nearby facilities

The frontend calls `GET /nearby-facilities` with a mission destination and a
radius of up to 50 km. The backend concurrently requests the Geoapify
hospital/clinic results and shelter results, deduplicates and sorts mapped
facilities, and caches searches. The response attribution
`© Geoapify | © OpenStreetMap contributors` is shown in the UI and map popups.

`name:en` from provider properties is preferred when non-empty. Otherwise, the
service may make a Place Details request for a facility with no verified
English name and uses only an explicitly verified English entry returned by
the provider. If none exists, the original provider name is retained; the
application does not translate or transliterate names. Successful and
unavailable enrichment results are cached separately. Place Details may use
additional Geoapify account credits; consult the provider's current plan and
usage dashboard for applicable charges. There is no automatic Overpass
fallback.

### Live rescue vehicle tracking

1. An operator creates an operator-entered vehicle profile and provisions a
   device with the trusted local CLI.
2. The credential is bound to that vehicle. The backend stores a hash, not the
   raw secret; the CLI displays the raw credential once.
3. The driver enters the credential in **Driver GPS Sharing** and verifies it.
   The interface requests browser location permission only after the driver
   selects **Start Sharing**.
4. The browser sends `latitude`, `longitude`, `accuracy_m`, and timezone-aware
   `recorded_at` to `POST /vehicles/{vehicle_id}/location` with bearer
   authorization. The server derives the authorized device and vehicle,
   stores server receive time, and sets GPS sharing state to `SHARING`.
5. **Stop Sharing** ends browser GPS locally and calls the authenticated
   `POST /vehicles/device/sharing/stop` endpoint. A confirmed stop sets
   `STOPPED` and records `VEHICLE_GPS_SHARING_STOPPED` in audit history without
   deleting the last telemetry.
6. The existing dashboard polls `GET /vehicles` every five seconds while the
   tracking workspace is active. It updates existing map markers and shows GPS
   freshness independently from vehicle operational status:
   - **Live:** latest server-received telemetry is at most 30 seconds old.
   - **Stale:** older than 30 seconds and at most two minutes old.
   - **Offline:** no telemetry, an invalid/future received time, or older than
     two minutes.

GPS sharing state (`SHARING`, `STOPPED`, or unknown) is distinct from freshness
and from operational status. GPS does not change a mission assignment or
vehicle status. Seeded `DEMO_SEED` coordinates are visibly identified as demo
data and are never treated as live telemetry. The browser stops sharing when
the user stops, the page becomes hidden, or the application session ends;
tracking is not reliable in the background. Use HTTPS outside local
development.

### Emergency resources and missions

FastAPI services expose vehicle, team, hospital, shelter, resource, mission,
deployment, and allocation workflows. Mission/resource changes and supported
vehicle operations are persisted locally and important successful operations
are recorded in audit history. These APIs demonstrate workflow rules; they do
not notify or dispatch real responders. Seeded hospitals, shelters, teams,
vehicles, and inventory are development data. Operator-entered profiles and
status values are also not independently verified.

### Detection and analytics

- **Image object detection:** the bundled YOLO checkpoint uses generic COCO
  classes and is not disaster-specific or validated as a disaster detector.
- **Image classification:** a local EfficientNet-based checkpoint is wired
  into the classification path; output is a model prediction and requires
  human review.
- **Video tracking:** combines YOLO detections with ByteTrack; experimental.
- **Change detection:** the ChangeFormer-compatible service compares images
  using an OpenCV image-difference baseline, not ChangeFormer.
- **Segmentation:** calls a configurable external SAM2-compatible service.
  The service, weights, and runtime are not bundled.
- **Detection history:** stored in a detection SQLite database. Detection
  uploads are local files associated with the running API process. The
  dashboard plots detection points; it does not calculate a density heatmap.
- **Weather:** Open-Meteo current/forecast data is external and does not issue
  official warnings.
- **Historical flood analytics:** summarizes bundled INDOFLOODS v1.0 source
  files. Gauge data and derived summaries are historical, not live forecasts,
  flood extents, or affected-population estimates.
- **Risk priority:** deterministic scoring from supplied data; not a trained
  disaster-prediction model.
- **Flood prediction:** `POST /predict-flood` intentionally returns HTTP 503.
  A model artifact name does not establish a valid input pipeline; preprocessing
  and feature compatibility remain unverified.

### AI assistant and document retrieval

Text uploads accept UTF-8 TXT and text-based PDF. PDF pages are extracted and
citations include page information when available. Scanned PDFs are rejected;
image OCR is unavailable because the referenced `EasyOCRScanner` implementation
is absent. Document status is stored in local JSON. The default vector index is
also local JSON and uses a legacy hash-vector compatibility provider; that
provider is not semantic embedding.

ChromaDB with 384-dimensional BGE-small embeddings is an optional, separate
path. It is not the default and is blocked until an explicit JSON-to-Chroma
migration validates its manifest, embedding identity, and records. Optional
hybrid retrieval combines lexical BM25 and dense candidates; Cross-Encoder
reranking is disabled by default.

General chat uses Ollama by default (`qwen3.5:4b` at
`http://localhost:11434`) or Gemini when explicitly configured. The local
knowledge fallback is rule-based and only answers when curated guidance
covers the question. Document-scoped responses use retrieved evidence and
citations; they do not execute operations. Translation is a limited
phrase-substitution dictionary, not NLLB machine translation. Speech may use
Google Speech Recognition if the optional dependency is installed; otherwise
the implementation can return an explicitly simulated transcript. The
knowledge graph is in memory, not Neo4j. Situation reports use a static
template.

## Database and persistence

| Data | Default storage | Notes |
|---|---|---|
| Rescue operations | `backend/rescue/data/rescue.sqlite3` | SQLite; records include vehicles, device credentials (hashed), missions, resources, allocations, teams, and audit history. |
| Detection history | `backend/rescue/data/detection.sqlite3` | SQLite; separately configurable. Detection upload files are stored beside this database. |
| Document status | `database/document_status.json` | Atomic local JSON status records. |
| Default document vectors | `database/qdrant_db.json` | Local JSON storage despite the legacy class name; no Qdrant server is used. |
| Optional Chroma collection | `database/chroma_bge_small_384_v1` | Only used after explicit, validated migration and configuration. |
| Weather and service caches | In process | Not shared across workers or restarts. |
| Conversation memory and knowledge graph | In process | Not durable. |

The rescue service uses a process-local vehicle/resource snapshot in addition
to SQLite persistence. Run one backend worker for local use; multi-worker
coordination is not guaranteed. Choose a fresh local data directory for a
faculty demo rather than pointing environment variables at valuable existing
data.

## Security and authentication

- Vehicle GPS endpoints require a device-specific bearer credential bound
  server-side to one vehicle. Clients cannot choose another vehicle for the
  credential.
- The raw device credential is displayed once during provisioning; only its
  SHA-256 hash is persisted. Keep the one-time output private.
- Driver credentials are held in frontend memory only, not in browser storage,
  URLs, or application source. Do not copy credentials into logs, screenshots,
  or support requests.
- The trusted vehicle administration CLI is a local operator tool, not a
  remotely authenticated account system. Other operator/resource APIs do not
  provide a full authenticated operator identity.
- Local development uses HTTP on loopback. Use HTTPS, secure secret handling,
  access controls, and a deployment review before exposing any service.
- CORS defaults to `http://localhost:5173` and
  `http://127.0.0.1:5173`; configured origins must be explicit HTTP(S) origins.
- Never put API keys or device credentials into `VITE_` variables. Vite embeds
  those values in browser-delivered assets.

## Installation prerequisites

Verified local development versions: Python 3.13.16, Node.js 24.22.0, and npm
11.19.1. Use Python 3.13 for the commands below. The frontend lockfile's tool
chain requires Node.js `^20.19.0`, `^22.13.0`, or `>=24`.

The backend requirements install the API, test, PDF, data, and vision
dependencies. CPU-only use is sufficient for the documented local workflow;
GPU acceleration is optional. Model inference performance depends on local
hardware. Internet access is needed for dependency installation and for
external integrations such as Geoapify and Open-Meteo.

## Windows PowerShell setup

Run commands from the repository root unless a step changes directory.

### 1. Create a Python environment and install dependencies

```powershell
Set-Location 'C:\path\to\GeoGuardianAI'
py -3.13 -m venv .venv-new
.\.venv-new\Scripts\python.exe -m pip install --upgrade pip
.\.venv-new\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location frontend
npm ci
Set-Location ..
```

If `.venv-new` already exists, reuse it rather than recreating it. These
commands are for local development; no Docker, Render, or Vercel configuration
is provided in the repository.

### 2. Configure Geoapify

Geoapify is required only for nearby-facility searches. It is not required to
start the frontend or backend. The root `.env.example` contains a placeholder,
not a working key.

```powershell
Set-Location 'C:\path\to\GeoGuardianAI'
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Replace the placeholder value for `GEOGUARDIAN_GEOAPIFY_API_KEY` with a key
from your Geoapify account. Keep `.env` local and private. The backend loads
the project-root `.env` automatically; process environment values take
precedence. Nearby search and conditional Place Details enrichment use the
provider account and may consume credits according to the provider's current
plan. The frontend must never receive this key.

### 3. Provision a vehicle for the GPS demonstration (optional)

In the backend PowerShell terminal, configure an isolated demo directory
before running the CLI. Replace every `YOUR_...` placeholder with operator
supplied values; vehicle profile coordinates are initial profile values, not
live GPS telemetry.

```powershell
Set-Location 'C:\path\to\GeoGuardianAI'
$demoData = Join-Path $env:LOCALAPPDATA 'GeoGuardianAI\demo'
New-Item -ItemType Directory -Force -Path $demoData | Out-Null
$env:GEOGUARDIAN_DATABASE_PATH = Join-Path $demoData 'rescue.sqlite3'
$env:GEOGUARDIAN_DETECTION_DATABASE_PATH = Join-Path $demoData 'detection.sqlite3'
$env:GEOGUARDIAN_VECTOR_DATABASE_PATH = Join-Path $demoData 'vector-index'
$env:GEOGUARDIAN_DOCUMENT_STATUS_PATH = Join-Path $demoData 'document_status.json'
$env:GEOGUARDIAN_CORS_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173'
$python = (Resolve-Path '.\.venv-new\Scripts\python.exe').Path

& $python -m backend.rescue.vehicle_device_admin profile `
  --vehicle-id "YOUR_UNIQUE_VEHICLE_ID" `
  --name "YOUR_VEHICLE_NAME" `
  --registration-number "YOUR_REGISTRATION_NUMBER" `
  --vehicle-type "YOUR_VEHICLE_TYPE" `
  --latitude YOUR_LATITUDE `
  --longitude YOUR_LONGITUDE `
  --status "YOUR_STATUS" `
  --capacity YOUR_CAPACITY

& $python -m backend.rescue.vehicle_device_admin register `
  --vehicle-id "YOUR_UNIQUE_VEHICLE_ID" `
  --label "YOUR_DEVICE_LABEL"
```

All profile fields shown are mandatory. `YOUR_VEHICLE_TYPE` must be one of
`AMBULANCE`, `FIRE_TRUCK`, `RESCUE_VEHICLE`, or `SUPPLY_TRUCK`.
`YOUR_STATUS` must be one of `AVAILABLE`, `ASSIGNED`, `IN_TRANSIT`,
`MAINTENANCE`, or `UNAVAILABLE`. Latitude and longitude must be valid decimal
coordinates; capacity must be a non-negative integer. The optional `--label`
may be omitted from the `register` command.

The `register` command prints the device ID and **one-time bearer credential**
to the terminal. Copy it securely for the driver; it cannot be retrieved by
printing it again. Do not put it in `.env`, source code, browser storage, or
logs. The API process loads vehicle profiles at startup, so provision the
profile before starting the backend.

### 4. Start the backend

Use the same backend terminal where the demo database paths were set. If you
are not demonstrating vehicle GPS, the demo path and vehicle provisioning
steps can be skipped.

```powershell
Set-Location 'C:\path\to\GeoGuardianAI'
$python = (Resolve-Path '.\.venv-new\Scripts\python.exe').Path
& $python -m uvicorn backend.rescue.main:app --host 127.0.0.1 --port 8000
```

The API is at `http://127.0.0.1:8000`. Swagger UI is
`http://127.0.0.1:8000/docs`, ReDoc is `http://127.0.0.1:8000/redoc`, and the
OpenAPI schema is `http://127.0.0.1:8000/openapi.json`. `GET /health` checks
process liveness only; it does not check provider or model availability.

### 5. Start the frontend in a second PowerShell terminal

```powershell
Set-Location 'C:\path\to\GeoGuardianAI\frontend'
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8000'
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173`. `VITE_API_BASE_URL` is optional and defaults to
`http://127.0.0.1:8000`; restart Vite after changing it. Never set secrets in
frontend environment variables.

### 6. Test GPS sharing

1. Confirm the operator profile and device were provisioned in the same demo
   database used by the backend.
2. Open **Driver GPS Sharing**, paste the one-time credential, and select
   **Verify device**. The assigned vehicle ID is shown by the application.
3. Select an update interval and **Start Sharing**, then grant browser
   location permission. Keep the page active.
4. Inspect `GET http://127.0.0.1:8000/vehicles` in the browser or API docs.
   The registered vehicle should include GPS fields such as
   `location_received_at`, `location_accuracy_m`, and `gps_sharing_state`.
   Profile coordinates without `location_received_at` are not live GPS.
5. Select **Stop Sharing**. After a successful stop, audit history can be
   checked at
   `GET http://127.0.0.1:8000/audit-events?event_type=VEHICLE_GPS_SHARING_STOPPED`.

The UI reports when sharing stops locally but the backend stop event cannot be
confirmed. Browser GPS permission and secure-context rules apply; use HTTPS
outside localhost development.

## Environment variables

No secret is required for basic application startup. The following variables
are the main local configuration points; all except Geoapify are optional for
the corresponding use case.

| Variable | Required when | Default / purpose |
|---|---|---|
| `GEOGUARDIAN_GEOAPIFY_API_KEY` | Searching nearby facilities | No default key; set it in the project-root `.env`. |
| `VITE_API_BASE_URL` | Frontend API is not at the default local URL | `http://127.0.0.1:8000`. Public frontend configuration only; never put secrets here. |
| `GEOGUARDIAN_DATABASE_PATH` | Isolating or relocating rescue data | `backend/rescue/data/rescue.sqlite3`. |
| `GEOGUARDIAN_DETECTION_DATABASE_PATH` | Isolating or relocating detection data | `backend/rescue/data/detection.sqlite3`. |
| `GEOGUARDIAN_VECTOR_DATABASE_PATH` | Isolating the default document index | `database`. |
| `GEOGUARDIAN_DOCUMENT_STATUS_PATH` | Relocating document status | `database/document_status.json`. |
| `GEOGUARDIAN_CORS_ORIGINS` | Using a frontend origin other than the defaults | `http://localhost:5173,http://127.0.0.1:5173`. |
| `GEOGUARDIAN_CHAT_PROVIDER` | Selecting a chat provider | `ollama`; supported values are `ollama`, `gemini`, and `local`. |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | Using Ollama chat | `http://localhost:11434`, `qwen3.5:4b`. Ollama must be running and the model available. |
| `GEMINI_API_KEY` | Selecting Gemini chat | Unset. Keep it only in the backend environment; Gemini is used only when selected. |
| `GEOGUARDIAN_SAM2_URL` | Calling the optional segmentation service | `http://127.0.0.1:8765/segment`; requires a separately hosted compatible service. |
| `GEOGUARDIAN_YOLO_WEIGHTS` | Selecting a non-default YOLO checkpoint | `models/yolo/yolo11n.pt`. |
| `GEOGUARDIAN_CLASSIFIER_CHECKPOINT` | Selecting a non-default classifier checkpoint | `models/disaster_classifier/efficientnet_b0.pth`. |

The source also defines optional controls for upload limits, weather caching,
RAG context length, embedding caches, and the explicit Chroma migration path.
Consult their defaults in the relevant modules before changing them. Do not
enable ChromaDB by setting a provider alone: the validated migration and
manifest are required.

## Tests and verification

Run from the repository root:

```powershell
.\.venv-new\Scripts\python.exe -m pytest -q
Set-Location frontend
npm test
npm run lint
npm run build
```

The backend suite covers API and service behavior including missions,
allocations, vehicle device authorization and telemetry, GPS stop auditing,
nearby facilities, detection, document ingestion/retrieval, weather, and
historical analytics. Frontend tests cover dashboard helpers and workflows
including facility presentation and vehicle/GPS tracking. These automated tests are not live provider tests and do not establish model
accuracy or operational readiness. Verification for this README update:

- Backend: `1292 passed`; two ChromaDB deprecation warnings.
- Frontend: `54 passed`; ESLint passed; production build passed.
- Vite reported a bundle-size advisory for the 749 kB minified JavaScript
  chunk; it did not fail the build.

## Troubleshooting

| Symptom | Checks |
|---|---|
| Geoapify search reports missing configuration | Set `GEOGUARDIAN_GEOAPIFY_API_KEY` in the root `.env`; restart the backend. A key is not needed for startup. |
| Browser cannot reach the API | Check that Uvicorn is running on port 8000, Vite uses the same base URL, and `GEOGUARDIAN_CORS_ORIGINS` contains the exact frontend origin. |
| Driver cannot verify a device | Confirm the credential was copied completely, the device has not been revoked, and the backend uses the database where it was provisioned. Never send the credential in a URL. |
| GPS permission is unavailable | Use localhost for development or HTTPS in deployment, grant browser location permission, and keep the page active. |
| Vehicle appears offline or not live | Verify telemetry was accepted and `location_received_at` is present. Profile coordinates and demo seeds are not GPS telemetry. |
| Stop is local but not confirmed | Check backend connectivity and then refresh `/audit-events`; the UI does not claim that a failed stop request was recorded. |
| Ollama chat is unavailable | Start Ollama and make the configured model available, select Gemini with a backend-only key, or use the limited `local` knowledge provider. |
| Optional SAM2 segmentation fails | Verify `GEOGUARDIAN_SAM2_URL` and the separate compatible service. No SAM2 service is started by this project. |
| Flood prediction returns 503 | This is intentional until the model's preprocessing and feature contract are verified. |
| Python package installation fails | Use the verified Python 3.13 environment and review the failing dependency's Windows/PyTorch compatibility. GPU support is optional. |

## Known limitations

- This is a prototype, not an emergency dispatch, notification, or official
  alerting system.
- No authenticated operator account or verified real-world identity is
  provided. The device credential authenticates GPS telemetry only.
- Facility discovery depends on Geoapify data and may consume account credits;
  mapped facilities do not imply verified operating status, capacity, or
  availability.
- Browser GPS is foreground-oriented and may stop when the tab is hidden.
- Demo seeds and operator-entered resource profiles are not verified
  operational resources.
- The default vehicle state is process-local as well as persisted; the
  application is not guaranteed to coordinate multiple backend workers.
- Route calculation is a deterministic straight-line/speed estimate, not
  road-network routing or live traffic.
- YOLO weights are generic COCO weights, not a validated disaster detector.
  The classifier predictions and video tracking are not operationally
  validated.
- Change detection is an OpenCV image-difference baseline. SAM2 requires an
  external service.
- Flood prediction intentionally returns HTTP 503; historical analytics are
  not live forecasting.
- The default document index uses legacy hash vectors rather than semantic
  embeddings. Chroma/BGE support requires explicit migration and activation.
- Scanned-PDF/image OCR is unavailable. Speech may use an external service or
  simulated fallback; translation is phrase substitution.
- Some monitoring metrics are fixed or simulated placeholders.
- No verified Docker, Render, or Vercel deployment configuration is included.

## Future scope

Potential future work, subject to validation and security review:

- Connect authenticated operators and verified resource/provider feeds.
- Validate disaster-specific models and the flood model's preprocessing
  contract before enabling predictions.
- Integrate road-network routing and official warning sources.
- Provision and monitor the external SAM2 service or remove the integration.
- Evaluate a production persistence and multi-worker strategy.
- Add deployment automation only after operational and security requirements
  are defined.

## Team contributions

Names and individual contributions were not verifiable from the source
repository. Keep these placeholders until the team confirms them:

| Contributor | Module placeholder |
|---|---|
| Member 1 — name to be confirmed | Disaster detection and monitoring |
| Member 2 — name to be confirmed | Emergency resource and mission management |
| Member 3 — name to be confirmed | AI assistant and document retrieval |
| Member 4 — name to be confirmed | Prediction and analytics |

## Institution and project credits

The existing project documentation credits **Team GeoGuardianAI** and
**Vishwakarma Institute of Technology (VIT Pune)**. Confirm the preferred
institutional wording and contributor names with the project team before
publication. External datasets, models, and services retain their respective
licenses, terms, and attribution requirements; see their source documentation.

The historical dataset is INDOFLOODS v1.0 by Sai Kiran Kuntla and Manabendra
Saharia (2025), DOI
[10.5281/zenodo.14584655](https://doi.org/10.5281/zenodo.14584655), licensed
CC BY 4.0. Its derived summaries do not imply author endorsement.

The repository includes an MIT license. This project is provided without
warranty and should not be used as the sole basis for emergency decisions.
