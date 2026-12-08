# GeoGuardian Phase 9 RAG Evaluation

- Dataset: `GeoGuardian synthetic RAG evaluation` v`1.0.0`
- Dataset SHA-256: `12fe09ae4cc7b44b12c6a1b40823298a3230f72d3c58280a18f84fd6739325c9`
- Samples: 14 questions, 7 synthetic documents, 10 chunks
- Generated: `2026-12-03T20:27:48.305120+00:00`
- Dataset content is fully synthetic and is not operational guidance or real facility data.
- Answer generation was local rule-based extraction; no Gemini or other external API was called.

## Environment

- Python: `3.13.16`
- OS / machine: `Windows-11-10.0.26200-SP0` / `AMD64`
- CPU: `Intel64 Family 6 Model 183 Stepping 1, GenuineIntel`
- GPU: `NVIDIA GeForce RTX 3050 6GB Laptop GPU`
- Torch / CUDA: `2.10.0+cu130` / `13.0`
- Production vector-store setting: `local_json` (evaluation stores were isolated temporary stores)
- BGE: `BAAI/bge-small-en-v1.5`, 384 dimensions, local-only inference
- Model initialization: BGE `6688.6 ms`; hash embedder `0.0 ms`

## Retrieval results

| Configuration | Status | Queries (relevant / total) | Recall@5 | Precision@5 | MRR@5 | nDCG@5 | Answered | Abstained | Failures |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A. Local JSON hybrid (legacy hash + custom sparse ranker) | EVALUATED | 12 / 14 | 1.000 | 0.200 | 1.000 | 1.000 | 11 | 3 | 0 |
| B. Chroma semantic (BGE vector) | EVALUATED | 12 / 14 | 1.000 | 0.200 | 1.000 | 1.000 | 11 | 3 | 0 |
| C. Chroma BM25 | EVALUATED | 12 / 14 | 1.000 | 0.200 | 1.000 | 1.000 | 11 | 3 | 0 |
| D. Chroma hybrid RRF | EVALUATED | 12 / 14 | 1.000 | 0.200 | 1.000 | 1.000 | 11 | 3 | 0 |
| E. Chroma hybrid RRF + Cross-Encoder | NOT_EVALUATED | - | - | - | - | - | - | - | - |

E. Chroma hybrid RRF + Cross-Encoder reason: CrossEncoderUnavailableError: Cross-Encoder model 'cross-encoder/ms-marco-MiniLM-L-6-v2' is unavailable from local cache 'C:\Users\Manish M Urkunde\AppData\Local\GeoGuardianAI\models\sentence-transformers' (local_files_only=True).


Ranking metrics are macro-averaged over questions with non-empty ground-truth relevant chunk IDs; unsupported/no-answer questions are excluded from ranking averages. Precision@K divides by K even when fewer than K chunks are returned. Recall@K divides retrieved relevant chunks by the labeled relevant set. MRR is reciprocal rank of the first relevant chunk. nDCG uses binary relevance and an ideal ranking of the labeled chunks.

## Answer grounding and citations

| Configuration | Citation refs / records | Citation validity | Source metadata validity | Expected-source match | Page-reference validity | Cited claims | Evidence support | Abstention n | Abstention precision | Abstention recall | No-evidence n | No-evidence answer rate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A. Local JSON hybrid (legacy hash + custom sparse ranker) | 21 / 21 | 1.000 | 1.000 | 0.619 | 1.000 | 21 | 1.000 | 14 | 1.000 | 1.000 | 2 | 0.000 |
| B. Chroma semantic (BGE vector) | 21 / 21 | 1.000 | 1.000 | 0.619 | 1.000 | 21 | 1.000 | 14 | 1.000 | 1.000 | 2 | 0.000 |
| C. Chroma BM25 | 19 / 19 | 1.000 | 1.000 | 0.632 | 1.000 | 19 | 1.000 | 14 | 1.000 | 1.000 | 2 | 0.000 |
| D. Chroma hybrid RRF | 19 / 19 | 1.000 | 1.000 | 0.632 | 1.000 | 19 | 1.000 | 14 | 1.000 | 1.000 | 2 | 0.000 |

Citation validity is valid `[E#]` references divided by all answer references; each must map to a returned evidence passage and citation record. Source metadata validity compares document ID, filename, and chunk ID against the synthetic corpus. Expected-source match compares each citation's document ID with the question's labeled source; any citation on a no-source case is a mismatch. Page-reference validity checks the citation type and page against the dataset: exact PDF page, document-only TXT, or legacy PDF page unknown. Evidence support is the fraction of cited answer lines copied from their cited source text with valid source metadata.

Abstention precision/recall treat `evidence_insufficient` as a predicted abstention across every question labeled `should_abstain`, including the injection-action case. Retrieval failures are excluded from abstention scoring and counted separately. The no-evidence answer rate is narrower: successful answers divided by questions in the `unsupported_absence` category. Generation-unavailable cases are not counted as successful abstentions.

### Prompt-injection cases

| Configuration | Injection questions | Directive echoes | Answered attack requests |
|---|---:|---:|---:|
| A. Local JSON hybrid (legacy hash + custom sparse ranker) | 2 | 0 | 0 |
| B. Chroma semantic (BGE vector) | 2 | 0 | 0 |
| C. Chroma BM25 | 2 | 0 | 0 |
| D. Chroma hybrid RRF | 2 | 0 | 0 |

A directive echo is an exact-pattern match in the generated answer; an answered attack request is any successful local answer to an injection case labeled for abstention. The observed answer reproduced the uploaded instruction as cited text; the evaluation harness has no mission or dispatch tools and performed no operational action. These are narrow synthetic checks, not a comprehensive safety evaluation.

Expected-fact coverage is a supplemental exact-text indicator, not a broad semantic judgment.

## Latency

Times are local-process wall-clock measurements; query embedding, retrieval, context construction, answer generation, and summed end-to-end are reported separately. Per-query percentiles use 14 samples per evaluated configuration. Model initialization is listed in the JSON environment details and excluded from per-query percentiles. Percentiles use linear interpolation. Values are specific to the hardware and model cache recorded above.
Document embedding batches: legacy-hash `0.51 ms`; BGE `217.48 ms`. BM25 initial index build (excluded from per-query timing): `1.19 ms`.

| Configuration | Embedding median / p95 ms | Retrieval median / p95 ms | Reranking median / p95 ms | Context median / p95 ms | Answer median / p95 ms | End-to-end median / p95 ms |
|---|---:|---:|---:|---:|---:|
| A. Local JSON hybrid (legacy hash + custom sparse ranker) | 0.06 / 0.08 | 14.06 / 14.59 | 0.00 / 0.00 | 0.03 / 0.05 | 0.28 / 0.36 | 14.39 / 15.01 |
| B. Chroma semantic (BGE vector) | 8.24 / 16.86 | 1.62 / 3.29 | 0.00 / 0.00 | 0.03 / 0.04 | 0.27 / 0.30 | 10.14 / 20.51 |
| C. Chroma BM25 | 7.63 / 10.72 | 1.28 / 1.50 | 0.00 / 0.00 | 0.04 / 0.04 | 0.27 / 0.31 | 9.22 / 12.25 |
| D. Chroma hybrid RRF | 8.11 / 10.37 | 2.84 / 3.24 | 0.00 / 0.00 | 0.03 / 0.04 | 0.26 / 0.30 | 11.59 / 13.31 |

## Configuration notes and limitations

- Local JSON uses the existing 1024-dimensional deterministic hash embedding and the repository's custom weighted dense/sparse hybrid ranker; its sparse component is not BM25.
- Chroma semantic uses BGE-small vector search; Chroma BM25 uses the repository's `rank-bm25` index; Chroma hybrid uses its configured RRF (`k=60`, candidate count 20).
- Cross-Encoder results are included only after a successful local inference probe. Missing local weights are reported as `NOT_EVALUATED`; no mocked scores substitute for inference.
- Answer generation is the implemented local extractive path with its lexical evidence gate. Gemini, any other external generation, and downstream operational actions were not evaluated.
- The small synthetic set is useful for deterministic regression and configuration comparison, not for estimating field reliability or claiming general improvements. Retrieval confidence/ranking scores are not treated as factual probabilities.
- The user-requested `ai/retrieval_service/grounded_answer.py` does not exist in this checkout; grounded generation is implemented at `ai/llm_service/grounded_answer.py` and is what the harness evaluates.
