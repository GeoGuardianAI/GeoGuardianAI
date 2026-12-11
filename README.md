# 🌍 GeoGuardian AI

> **A disaster-response software prototype with local models, external data providers, and clearly identified demo workflows**

GeoGuardian AI brings together image analysis, emergency-resource workflows, document search, weather data, and historical analytics. It is not a live emergency dispatch system: resource records may be demo data, detections are model outputs for operator review, and no feature verifies a real-world disaster by itself.

---

#  Problem Statement

Natural disasters such as floods, wildfires, earthquakes, and landslides cause massive human and economic losses. Existing disaster management systems often lack:

- Early disaster prediction
- Real-time disaster detection
- Intelligent emergency resource allocation
- AI-assisted decision support
- Unified monitoring dashboard

The current implementation is a prototype. It does not provide verified real-time disaster feeds, validated future flood predictions, or real-world dispatch.

---

# Key Features

### 🛰 Disaster Detection
- Local YOLO object detection and image classification; confidence scores are not measured accuracy or disaster verification.
- ByteTrack video tracking uses YOLO detections and is experimental.
- SAM2 segmentation calls a separately hosted HTTP service; no SAM2 service or model is bundled.
- The ChangeFormer-compatible endpoint runs an OpenCV image-difference baseline, not ChangeFormer.
- Detection history is persisted locally. The map shows detection points, not a density heatmap.

---

### 🚑 Emergency Response

- Hospitals, shelters, vehicles, teams, and inventory are deterministic demo records, not live resource feeds.
- Mission and allocation changes persist in local application databases; they do not dispatch real responders.
- Route distances and durations are straight-line/speed estimates, not road routing or live navigation.
- Rescue recommendation and risk scores are deterministic heuristics over supplied/local data.

---

### 🤖 AI Intelligence

- TXT and text-based PDF uploads are extracted and indexed in a local JSON store; this is not a Qdrant service.
- The legacy JSON index uses explicitly identified 1024-dimensional hash vectors. The validated BGE-small Chroma collection uses separate 384-dimensional semantic vectors; the default application store remains `local_json`, and the two vector types are never mixed.
- When ChromaDB is explicitly enabled, document search combines BGE semantic candidates with `rank-bm25` lexical candidates using Reciprocal Rank Fusion. This path does not change the default `local_json` retrieval behavior.
- Optional Chroma hybrid reranking uses the locally cached Sentence Transformers Cross-Encoder `cross-encoder/ms-marco-MiniLM-L-6-v2` after RRF. It is disabled by default; when enabled but unavailable, retrieval reports the failure and retains RRF order.
- Document metadata and entity extraction uses deterministic keyword and regular-expression rules, not an NLP model.
- General chat retains its existing provider behavior. Document-scoped chat uses bounded retrieved evidence and source citations; its local path is rule-based extractive answering, not a local generative model. Gemini document answers must cite supplied evidence IDs and fall back or abstain when evidence or citations are insufficient. Uploaded text is treated as untrusted data and cannot trigger operational actions.
- Speech uses the Google Speech Recognition API when available; simulated filename/default transcripts are explicitly identified.
- Translation is a limited phrase-substitution dictionary, not NLLB machine translation.
- The knowledge graph is an in-memory local structure, not Neo4j.
- Situation reports use a static template; supplied values are not independently verified.

Document uploads accept UTF-8 TXT and text-based PDF (`pypdf`) files through
`POST /upload-document`; `GET /documents` reports persisted processing status.
Uploads compare the SHA-256 of normalized extracted text, not filenames. An
identical upload is recorded with `duplicate` status and a reference to the
existing indexed document; it does not add chunks. Duplicate check-and-index
is serialized across requests within one application process. The local JSON
store has no cross-process transaction or lock, so run one upload worker or
add inter-process coordination before deploying multiple workers.
PDF text is extracted page by page; new PDF chunks retain the one-based source
page and character offsets within that page. TXT citations are document-only.
Existing migrated chunks without reliable page metadata remain marked as page
unknown; total PDF page count is not used as a citation. PDFs without
extractable text (including scanned PDFs) are rejected without OCR. Chat can
be scoped to an indexed upload with the `document_id` filter; browser chat
sessions are isolated using the session identifier supplied to `/chat`.
Although image extensions are accepted by the upload schema, the referenced
`EasyOCRScanner` implementation is absent from this repository; image OCR
requests therefore report the feature as unavailable rather than indexed.

---

### 📈 Prediction & Analytics

- Weather forecasts come from the external Open-Meteo API and are model estimates, not local sensor readings or official warnings.
- Historical flood analytics describe the bundled INDOFLOODS dataset; they are not future predictions or early warnings.
- Flood prediction returns HTTP 503 until the original model preprocessing and feature contract can be verified.
- The risk-priority endpoint applies a deterministic weighted formula; it is not a trained prediction model.
- AI monitoring exposes local document counts alongside simulated hardware and fixed placeholder performance metrics; system health is not assessed.

## Status terminology

| Status | Meaning in this repository |
|---|---|
| **LOCAL** | Computed or persisted by this application; this does not imply a verified external/live source. |
| **EXTERNAL API** | Requires a separately reachable provider; a successful request is not a guarantee of official or sensor-verified data. |
| **HEURISTIC / ESTIMATE** | Deterministic formula, model estimate, or straight-line approximation; not a validated forecast or road route. |
| **DEMO / SIMULATED** | Seeded resource records or generated placeholder output; not live operational data. |
| **FALLBACK** | A reduced local behavior is used because the primary model/provider is unavailable; the response identifies that path where applicable. |
| **UNAVAILABLE** | The feature is deliberately not presented as active until its dependency or contract is verified. |

---

# 🏗 System Architecture

```
 React / Vite dashboard
     │
 FastAPI endpoints
  ├─ Local SQLite: detection, missions, rescue records
  ├─ Local JSON: document status and vector index
  ├─ Local YOLO / classifier models
  ├─ Optional external services: Open-Meteo, Gemini, speech API, SAM2
  └─ Historical INDOFLOODS analytics
```

---

# 💻 Tech Stack

## Frontend

- React.js
- Vite
- Leaflet

## Backend

- FastAPI
- Python
- REST APIs

## AI / ML

- Local YOLO and EfficientNet image models
- OpenCV change-detection baseline
- ByteTrack video tracking
- Optional HTTP SAM2 service
- Optional Gemini/Ollama generation; local rule-based fallback

## Database

- SQLite for rescue and detection records
- JSON files for document status and local retrieval index
- In-memory knowledge graph

## Deployment

- No production deployment target or live operational integration is verified by this repository.

---

# 📂 Project Structure

```
GeoGuardianAI/
├── ai/                         # RAG, orchestration, reports, speech, translation
├── backend/
│   └── rescue/
│       ├── main.py             # FastAPI app and router registration
│       ├── api/                # Rescue, weather, analytics, and flood endpoints
│       ├── integrations/
│       │   └── member1_detection/
│       ├── models/
│       ├── services/
│       └── tests/
├── database/                   # Local JSON-backed document vector index
├── datasets/
│   └── source_data/indofloods_v1.0/
├── frontend/
│   ├── src/
│   ├── package.json
│   └── vite.config.js
├── models/
│   ├── yolo/
│   └── disaster_classifier/
├── scripts/
│   └── flood_prediction/
├── pytest.ini
└── README.md
```

---

# 👥 Team Modules

| Member | Module |
|---------|--------|
| Member 1 | Disaster Detection & Monitoring |
| Member 2 | Emergency Resource Management |
| Member 3 | AI Intelligence (RAG) |
| Member 4 | Prediction & Analytics |

---

# 🔄 Development Workflow

```
Feature Branch

↓

Development

↓

Commit

↓

Push

↓

Pull Request

↓

Review

↓

Merge into develop

↓

Release to main
```

---

# Local development setup

The commands below are for Windows PowerShell and run from the repository root.
Use a fresh, dedicated directory for demo persistence; do not point the database
variables at existing user or production data.

## Prerequisites

- Python 3.10 or later. The current checked environment was Python 3.13.16.
- Node.js `^20.19.0` or `>=22.12.0` as required by the locked Vite version; the
  current checked environment was Node.js 24.22.0.
- npm and Git.
- For image model inference, compatible PyTorch/torchvision/Pillow installations
  and the local model checkpoints described below.
- Internet access is needed for Open-Meteo and optional external providers.

## Install dependencies

From the repository root:

```powershell
py -3.13 -m venv .venv-new
.\.venv-new\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location frontend
npm ci
Set-Location ..
```

If `.venv-new` already exists, do not recreate it; activate or use its Python
executable directly. `backend\requirements.txt` contains the FastAPI runtime,
the data/vision libraries, PDF extraction (`pypdf`), pytest, and the pinned
Sentence Transformers and Transformers packages. Sentence Transformers
5.1.2 supports Python 3.9+ and PyTorch 1.11+; choose a PyTorch build compatible
with the target Windows CPU/GPU. The local JSON index does not require Qdrant.
`speech_recognition`, EasyOCR, SAM2, and Gemini remain optional or separately
hosted.

## Embedding model setup (Phase 2)

The configured semantic model is `BAAI/bge-small-en-v1.5`. It returns
384-dimensional embeddings; query and document text use the same model and
preprocessing, and output vectors are L2-normalized. Model loading is lazy,
batched, and local-only by default. Importing the backend does not load model
weights.

Model downloads are a separate, explicit action. From the repository root,
after installing `backend\requirements.txt`, run:

```powershell
$projectRoot = (Get-Location).Path
$embeddingCache = Join-Path $env:LOCALAPPDATA 'GeoGuardianAI\models\sentence-transformers'
& "$projectRoot\.venv-new\Scripts\python.exe" -m scripts.download_embedding_model --download --cache-dir $embeddingCache
```

The `--download` flag is required to permit network access. For the explicit
Phase 3 Chroma migration, configure local-only semantic-provider settings after
the model is cached:

```powershell
$env:GEOGUARDIAN_EMBEDDING_PROVIDER = 'sentence_transformers'
$env:GEOGUARDIAN_EMBEDDING_MODEL = 'BAAI/bge-small-en-v1.5'
$env:GEOGUARDIAN_EMBEDDING_CACHE_DIR = $embeddingCache
$env:GEOGUARDIAN_EMBEDDING_LOCAL_ONLY = 'true'
$env:GEOGUARDIAN_EMBEDDING_BATCH_SIZE = '32'
```

**Safe default:** the active JSON vector store still requires
1024-dimensional vectors, and its persisted records are legacy hash vectors.
The application rejects the 384-dimensional semantic provider in this mode.
Keep
`GEOGUARDIAN_EMBEDDING_PROVIDER=hash_fallback` (the compatibility default)
for the current upload and chat pipeline. If a selected semantic model is
missing or fails to load, the service reports it as unavailable and does not
silently substitute hash vectors. Legacy hash vectors remain deterministic
lexical-like compatibility vectors; they are not semantic embeddings.

## Persistent ChromaDB and migration (Phase 3)

The backend includes a persistent ChromaDB adapter, pinned to
`chromadb==1.5.9`. Its separate, versioned default directory is
`database/chroma_bge_small_384_v1`, with collection
`geoguardian_bge_small_384`. Collections record their model and dimension
identity, and the adapter supplies vectors directly rather than allowing
ChromaDB to generate embeddings.

The production vector-store default remains `local_json`; neither uploads nor
chat switch stores automatically. The original `database/qdrant_db.json`
remains the rollback source. The migration utility validates source records
without altering that file or `database/document_status.json`. It never uses
the old 1024-dimensional hash vectors as semantic vectors; execution re-embeds
the stored chunk text with BGE-small and requires successful local inference.

Start with a read-only dry run from the project root:

```powershell
& ".\.venv-new\Scripts\python.exe" -m scripts.migrate_json_to_chroma --dry-run
```

After provisioning and locally caching the model using the explicit download
instructions above, migration requires the separate `--execute` flag:

```powershell
& ".\.venv-new\Scripts\python.exe" -m scripts.migrate_json_to_chroma --execute
```

The utility validates legacy chunk IDs as
`<document_id>_chunk_<non-negative index>`, checks the ID prefix against
`metadata.document_id`, and accepts only `hash_fallback` records with 1024-value
vectors. Missing legacy model metadata is recorded as missing; it is never
interpreted as semantic embeddings. Migration creates fresh 384-dimensional
BGE-small vectors and records source and target providers, dimensions, model,
collection identity, source hash, and validation results in the manifest.

The manifest remains `in_progress` until stored IDs, embedding identities,
dimensions, and persistence after reopening ChromaDB have all passed. It is
safe to rerun against the same source; records are upserted by their existing
chunk IDs. A failed migration leaves its incomplete data in place and cannot
enable semantic mode.

Only after migration succeeds may an operator explicitly opt into the
validated Chroma store:

```powershell
$env:GEOGUARDIAN_VECTOR_STORE_PROVIDER = 'chromadb'
$env:GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE = 'validated'
$env:GEOGUARDIAN_EMBEDDING_PROVIDER = 'sentence_transformers'
$env:GEOGUARDIAN_EMBEDDING_MODEL = 'BAAI/bge-small-en-v1.5'
$env:GEOGUARDIAN_EMBEDDING_DIMENSION = '384'
```

At startup the backend requires the cached model to initialize and generate a
probe embedding, checks the migration manifest against the collection and
original JSON source hash, and verifies record identity and dimensions. If any
check fails, startup refuses Chroma activation. Phase 3 migration remains
pending until the model is cached and an explicit migration is successfully
executed.

## Start the backend

For Geoapify local development, copy the root `.env.example` to `.env` once and
replace its placeholder with your key. The backend loads this project-root file
automatically, including when started from another working directory; existing
system environment variables take precedence. Keep the key out of frontend
`VITE_` variables.

For an isolated demo database, choose a new directory (the example uses
`%LOCALAPPDATA%\GeoGuardianAI\demo`). Reuse it only when you intend to resume
that demo's local records.

```powershell
$projectRoot = (Get-Location).Path
$demoData = Join-Path $env:LOCALAPPDATA 'GeoGuardianAI\demo'
New-Item -ItemType Directory -Force -Path $demoData | Out-Null

$env:GEOGUARDIAN_DATABASE_PATH = Join-Path $demoData 'rescue.sqlite3'
$env:GEOGUARDIAN_DETECTION_DATABASE_PATH = Join-Path $demoData 'detection.sqlite3'
$env:GEOGUARDIAN_VECTOR_DATABASE_PATH = Join-Path $demoData 'vector-index'
$env:GEOGUARDIAN_DOCUMENT_STATUS_PATH = Join-Path $demoData 'document_status.json'
$env:GEOGUARDIAN_CORS_ORIGINS = 'http://localhost:5173,http://127.0.0.1:5173'
$env:GEOGUARDIAN_CHAT_PROVIDER = 'ollama'

& "$projectRoot\.venv-new\Scripts\python.exe" -m uvicorn backend.rescue.main:app --host 127.0.0.1 --port 8000
```

Run this from the repository root. The database variables keep demo writes out
of the repository's existing SQLite files; `GEOGUARDIAN_VECTOR_DATABASE_PATH`
isolates uploaded document chunks as well. If a selected demo directory already
contains data you do not want changed, choose another directory instead.
To start from another working directory, set `$projectRoot` to the absolute
repository path and add `--app-dir "$projectRoot"` to the Uvicorn command.

## Start the frontend

In a second PowerShell terminal:

```powershell
$projectRoot = 'C:\path\to\GeoGuardianAI'
Set-Location "$projectRoot\frontend"
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8000'
npm run dev -- --host 127.0.0.1 --port 5173
```

`VITE_API_BASE_URL` defaults to `http://127.0.0.1:8000`; setting it explicitly
as above documents the local pairing. Restart Vite after changing it. Never put
secrets in a `VITE_` variable because Vite embeds those values in browser code.
The backend defaults to the two local Vite CORS origins shown above. Additional
origins can be set as a comma-separated list of HTTP(S) origins without paths,
credentials, or wildcard entries.
Tactical Copilot uses the local Ollama model `qwen3.5:4b` by default. Set
`GEOGUARDIAN_CHAT_PROVIDER` to `gemini` to explicitly opt in to Gemini. If the
selected generator is unavailable, the Local Knowledge Assistant answers only
when its curated disaster guidance covers the question; unrelated questions
receive an explicit provider-unavailable response. Set the provider to `local`
to select the legacy knowledge-only behavior. General chat uses bounded
session history; Ollama generation is non-streaming and returns only final
answer content.
Document-scoped answers cite passages as `[E1]`, `[E2]`, etc. Citations retain
document and chunk identity, with a PDF page only when the indexed source page
is known. The default grounded context budget is 16,000 characters and can be
changed with `GEOGUARDIAN_RAG_CONTEXT_MAX_CHARS`. Insufficient evidence is
reported explicitly rather than filled with unrelated general knowledge.

## Offline RAG evaluation

Run the synthetic Phase 9 benchmark from the repository root with:

```powershell
.\.venv-new\Scripts\python.exe -m scripts.evaluate_rag
```

The harness uses temporary isolated stores and writes machine-readable results
and a Markdown report under `evaluation/results/`. It does not activate or
modify the production vector store, access Gemini, or download models. BGE
semantic configurations require the model to already be cached locally;
Cross-Encoder evaluation is marked `NOT_EVALUATED` unless local model inference
actually succeeds. The bundled dataset is small and synthetic, so results are
regression measurements rather than estimates of operational reliability.

## Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `GEOGUARDIAN_DATABASE_PATH` | Rescue SQLite database | `backend/rescue/data/rescue.sqlite3` |
| `GEOGUARDIAN_DETECTION_DATABASE_PATH` | Detection-history SQLite database | `backend/rescue/data/detection.sqlite3` |
| `GEOGUARDIAN_VECTOR_DATABASE_PATH` | Local JSON vector-index directory (when using `local_json`) | `database` |
| `GEOGUARDIAN_VECTOR_STORE_PROVIDER` | Vector store (`local_json` or `chromadb`) | `local_json` |
| `GEOGUARDIAN_CHROMA_PERSIST_DIRECTORY` | Chroma persistent directory; relative paths resolve from project root | `database/chroma_bge_small_384_v1` |
| `GEOGUARDIAN_CHROMA_COLLECTION` | Chroma collection identity | `geoguardian_bge_small_384` |
| `GEOGUARDIAN_EMBEDDING_DIMENSION` | Expected Chroma embedding dimension | `384` |
| `GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE` | Activation gate (`pending` or `validated`) | `pending` |
| `GEOGUARDIAN_HYBRID_CANDIDATE_COUNT` | Dense and BM25 candidates fetched before fusion (ChromaDB) | `20` |
| `GEOGUARDIAN_HYBRID_RRF_K` | Reciprocal Rank Fusion constant; higher values reduce rank gaps | `60` |
| `GEOGUARDIAN_RERANKING_ENABLED` | Enable optional Cross-Encoder after hybrid RRF | `false` |
| `GEOGUARDIAN_CROSS_ENCODER_MODEL` | Sentence Transformers Cross-Encoder model | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| `GEOGUARDIAN_CROSS_ENCODER_CACHE_DIR` | Local Cross-Encoder model cache; defaults to embedding cache | `%LOCALAPPDATA%\GeoGuardianAI\models\sentence-transformers` |
| `GEOGUARDIAN_CROSS_ENCODER_LOCAL_ONLY` | Restrict Cross-Encoder loading to local cache files | `true` |
| `GEOGUARDIAN_RERANKING_CANDIDATE_LIMIT` | Maximum RRF candidates sent to the Cross-Encoder | `20` |
| `GEOGUARDIAN_RERANKING_BATCH_SIZE` | Cross-Encoder inference batch size | `8` |
| `GEOGUARDIAN_DOCUMENT_STATUS_PATH` | Document processing status JSON | `database/document_status.json` |
| `GEOGUARDIAN_CORS_ORIGINS` | Allowed credentialed CORS origins | `http://localhost:5173,http://127.0.0.1:5173` |
| `GEOGUARDIAN_CHAT_PROVIDER` | Chat provider (`ollama`, `gemini`, or legacy `local`) | `ollama` |
| `OLLAMA_BASE_URL` | Local Ollama API base URL | `http://localhost:11434` |
| `OLLAMA_MODEL` | Ollama chat model | `qwen3.5:4b` |
| `OLLAMA_TIMEOUT_SECONDS` | Ollama request timeout | `120` |
| `OLLAMA_NUM_CTX` | Ollama context size (bounded to 1,024–8,192) | `4096` |
| `OLLAMA_NUM_PREDICT` | Maximum generated tokens (bounded to 1–2,048) | `1024` |
| `GEOGUARDIAN_RAG_CONTEXT_MAX_CHARS` | Maximum rendered evidence context size for document answers | `16000` |
| `GEOGUARDIAN_EMBEDDING_PROVIDER` | Embedding provider (`hash_fallback` or `sentence_transformers`) | `hash_fallback` (safe default) |
| `GEOGUARDIAN_EMBEDDING_MODEL` | Sentence Transformers model name | `BAAI/bge-small-en-v1.5` |
| `GEOGUARDIAN_EMBEDDING_CACHE_DIR` | Local embedding model cache | `%LOCALAPPDATA%\GeoGuardianAI\models\sentence-transformers` |
| `GEOGUARDIAN_EMBEDDING_LOCAL_ONLY` | Load only locally cached model files | `true` |
| `GEOGUARDIAN_EMBEDDING_BATCH_SIZE` | Maximum texts per embedding batch | `32` |
| `VITE_API_BASE_URL` | Frontend API base URL | `http://127.0.0.1:8000` |
| `GEOGUARDIAN_YOLO_WEIGHTS` | Local YOLO checkpoint | `models/yolo/yolo11n.pt` |
| `GEOGUARDIAN_YOLO_DEVICE` | `cpu`, `cuda`, or a CUDA device | Automatic CUDA/CPU selection |
| `GEOGUARDIAN_CLASSIFIER_CHECKPOINT` | Local image classifier checkpoint | `models/disaster_classifier/efficientnet_b0.pth` |
| `GEOGUARDIAN_SAM2_URL` | Separately hosted SAM2 endpoint | `http://127.0.0.1:8765/segment` |
| `GEMINI_API_KEY` | Optional key for Gemini-backed generation | Unset |
| `GEMINI_MAX_OUTPUT_TOKENS` | Gemini Interactions response token limit | `4096` |
| `GEOGUARDIAN_WEATHER_FORECAST_DAYS` | Open-Meteo forecast horizon (1–16 days) | `7` |
| `GEOGUARDIAN_WEATHER_CACHE_TTL_SECONDS` | In-memory weather cache lifetime | `300` |
| `GEOGUARDIAN_MAX_UPLOAD_SIZE_BYTES` | Document upload limit | `10485760` (10 MiB) |

Gemini requests are made only when `GEOGUARDIAN_CHAT_PROVIDER=gemini`.
| `GEOGUARDIAN_MAX_SPEECH_UPLOAD_SIZE_BYTES` | Audio upload limit | `10485760` (10 MiB) |
| `GEOGUARDIAN_IMAGE_UPLOAD_MAX_BYTES` | Detection image upload limit | `52428800` (50 MiB) |
| `GEOGUARDIAN_VIDEO_UPLOAD_MAX_BYTES` | Detection video upload limit | `1073741824` (1 GiB) |
| `GEOGUARDIAN_DETECTION_UPLOAD_STORAGE_MAX_BYTES` | Detection upload storage limit | `2147483648` (2 GiB) |

The database paths are read by their respective backend components. Keep
optional credentials in the backend process environment; do not commit them or
put them in frontend configuration.

## Models and datasets

- The default YOLO checkpoint is `models/yolo/yolo11n.pt`. It is a generic
  detector, not a validated disaster detector.
- Image classification uses
  `models/disaster_classifier/efficientnet_b0.pth` and compatible PyTorch,
  torchvision, and Pillow packages.
- Historical analytics read the bundled CSV files under
  `datasets/source_data/indofloods_v1.0/`.
- Flood prediction intentionally returns HTTP 503. Its model and feature
  artifacts are not loaded or used until the original preprocessing and feature
  contract is verified.
- SAM2 weights and its standalone HTTP service are not included. The configured
  URL must point to a separately provisioned compatible service.

## API documentation

With the backend running, use Swagger UI at
`http://127.0.0.1:8000/docs`, ReDoc at `http://127.0.0.1:8000/redoc`, and the
OpenAPI schema at `http://127.0.0.1:8000/openapi.json`. `/health` is a
process-liveness check only; it does not verify external providers or model
health.

## Tests and checks

From the repository root:

```powershell
.\.venv-new\Scripts\python.exe -m pytest -q
Set-Location frontend
npm run lint
npm run build
```

## Recommended demo workflow

1. **Detection:** upload a supported image, inspect local model detections and
   evidence, then explicitly confirm an incident before creating a mission.
   The result is model output, not proof of a real disaster.
2. **Rescue management:** use the seeded demo hospitals, shelters, teams,
   vehicles, and inventory. Create or review a mission, allocate and release
   resources, and advance mission status. These actions change local records;
   they do not dispatch responders.
3. **AI intelligence:** upload a UTF-8 TXT or text-based PDF, confirm indexed
   status, scope chat to that document, and review retrieved sources and
   provider/fallback metadata. Scanned PDFs are not OCR-processed.
4. **Prediction and analytics:** inspect Open-Meteo forecasts (external,
   model-based estimates), historical INDOFLOODS descriptions, and the
   deterministic risk-priority calculation. Confirm flood prediction remains
   unavailable; do not present simulated hardware metrics as measurements.

## Known limitations

- No authenticated operator identity, live dispatch, hospital/resource feed,
  live sensor feed, or verified real-time disaster detection is provided.
- Route calculations are straight-line estimates, not road navigation.
- The ChangeFormer-compatible endpoint uses an OpenCV difference baseline.
- Image OCR is unavailable because the referenced `EasyOCRScanner` module is
  absent. Scanned PDFs are rejected.
- Phase 2 adds BGE-small embedding support, but the current 1024-dimensional
  JSON index remains on legacy hash vectors until Phase 3. Semantic mode is
  deliberately rejected against that store; it does not fall back silently.
- Speech may use the external Google Speech Recognition API or a clearly
  identified simulated fallback. Translation is phrase substitution, not NLLB.
- External LLM output is not guaranteed grounded or fact-verified; the local
  rule-based fallback only returns matching retrieved passages.
- Hardware/performance metrics are simulated or fixed placeholders, and system
  health is not assessed.
- Flood prediction remains unavailable (HTTP 503); no prediction accuracy is
  claimed.

## License and project team

This project is licensed under the MIT License and developed by Team GeoGuardian
AI at Vishwakarma Institute of Technology (VIT Pune).
