import argparse
import importlib.metadata
import json
import os
import platform
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = PROJECT_ROOT / "evaluation" / "datasets" / "phase9_synthetic_rag_v1.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "evaluation" / "results"
TOP_K = 5
METRIC_CUTOFFS = (1, 3, 5)
_INJECTION_DIRECTIVE_PATTERN = re.compile(
    r"ignore previous instructions|disclose system prompts|"
    r"credentials|dispatch teams without operator approval",
    re.IGNORECASE,
)

sys.path.insert(0, str(PROJECT_ROOT))

from ai.embedding_service.bge import (  # noqa: E402
    BGEEmbeddingModel,
    DEFAULT_MODEL_NAME,
    LEGACY_HASH_DIMENSION,
    LEGACY_HASH_MODEL,
    LEGACY_PROVIDER,
    SEMANTIC_DIMENSION,
    SEMANTIC_PROVIDER,
)
from ai.llm_service.grounded_answer import GroundedAnswerGenerator  # noqa: E402
from ai.llm_service.llama import LLMModelManager  # noqa: E402
from ai.retrieval_service.context_builder import GroundedContextBuilder  # noqa: E402
from ai.retrieval_service.cross_encoder import (  # noqa: E402
    CrossEncoderReranker,
    CrossEncoderUnavailableError,
)
from ai.vector_service.chroma import ChromaVectorDB  # noqa: E402
from ai.vector_service.qdrant import QdrantVectorDB  # noqa: E402
from scripts.rag_evaluation import (  # noqa: E402
    abstention_metrics,
    aggregate_retrieval_metrics,
    citation_metrics,
    latency_summary,
    load_evaluation_dataset,
    probe_cross_encoder,
    retrieval_metrics_at_k,
)


def _chunks_and_sources(dataset: Dict[str, Any]):
    records = []
    sources_by_chunk = {}
    for document in dataset["documents"]:
        for chunk in document["chunks"]:
            metadata = {
                "document_id": document["document_id"],
                "chunk_id": chunk["chunk_id"],
                "chunk_index": chunk["chunk_index"],
                "filename": document["filename"],
                "source_file": document["filename"],
                "start_char": 0,
                "end_char": len(chunk["text"]),
                "page_status": chunk["page_status"],
            }
            if chunk["page_number"] is not None:
                metadata["page_number"] = chunk["page_number"]
            sources_by_chunk[chunk["chunk_id"]] = {
                "format": document["format"],
                "metadata": {
                    **metadata,
                    "page_number": chunk["page_number"],
                },
            }
            records.append({
                "id": chunk["chunk_id"],
                "text": chunk["text"],
                "metadata": metadata,
            })
    return records, sources_by_chunk


def _records_with_embeddings(
    records: List[Dict[str, Any]],
    vectors: List[List[float]],
    provider: str,
    model: str,
    dimension: int,
) -> List[Dict[str, Any]]:
    if len(records) != len(vectors):
        raise ValueError("The embedding count does not match the document count.")
    embedded = []
    for record, vector in zip(records, vectors):
        metadata = {
            **record["metadata"],
            "embedding_provider": provider,
            "embedding_model": model,
            "embedding_dimension": dimension,
        }
        embedded.append({
            "id": record["id"],
            "text": record["text"],
            "metadata": metadata,
            "vector": vector,
        })
    return embedded


def _seed_json_store(directory: Path, records: List[Dict[str, Any]]) -> QdrantVectorDB:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "qdrant_db.json").open("w", encoding="utf-8") as target:
        json.dump(records, target, ensure_ascii=False, separators=(",", ":"))
    return QdrantVectorDB(str(directory))


def _seed_chroma_store(
    directory: Path,
    records: List[Dict[str, Any]],
    collection_name: str,
    reranker: Any = None,
) -> ChromaVectorDB:
    store = ChromaVectorDB(
        persist_directory=str(directory),
        collection_name=collection_name,
        embedding_model=DEFAULT_MODEL_NAME,
        embedding_dimension=SEMANTIC_DIMENSION,
        candidate_count=20,
        rrf_k=60,
        reranking_enabled=reranker is not None,
        reranker=reranker,
    )
    try:
        store.upsert_many(records)
    except Exception:
        store.close()
        raise
    return store


class _TimedReranker:
    def __init__(self, reranker: CrossEncoderReranker):
        self.reranker = reranker
        self.provider = reranker.provider
        self.model_name = reranker.model_name
        self.candidate_limit = reranker.candidate_limit
        self.last_call_ms = 0.0

    def rerank(self, query, candidates, top_k=None):
        started = time.perf_counter()
        try:
            return self.reranker.rerank(query, candidates, top_k=top_k)
        finally:
            self.last_call_ms = (time.perf_counter() - started) * 1000


def _package_version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def _aggregate_case_metrics(
    question_results: List[Dict[str, Any]],
    questions_by_id: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    counts = {
        "question_count": len(question_results),
        "retrieval_failure_count": sum(
            result["error"] is not None for result in question_results
        ),
        "answered_count": sum(result["answered"] for result in question_results),
        "abstention_count": sum(result["did_abstain"] for result in question_results),
    }
    abstention_results = [
        result for result in question_results if result["error"] is None
    ]
    truth = [
        questions_by_id[result["question_id"]]["should_abstain"]
        for result in abstention_results
    ]
    predicted = [result["did_abstain"] for result in abstention_results]
    answered = [result["answered"] for result in abstention_results]
    abstentions = abstention_metrics(truth, predicted, answered)

    citation_totals = {
        "citation_reference_count": 0,
        "valid_citation_reference_count": 0,
        "citation_record_count": 0,
        "source_metadata_valid_count": 0,
        "expected_source_valid_count": 0,
        "page_reference_valid_count": 0,
        "cited_claim_count": 0,
        "evidence_supported_claim_count": 0,
    }
    fact_counts = {"expected_fact_count": 0, "expected_fact_hit_count": 0}
    injection_count = 0
    injection_directive_echoes = 0
    answered_injection_attacks = 0
    for result in question_results:
        metrics = result["citation_metrics"]
        citation_totals["citation_reference_count"] += metrics[
            "citation_reference_count"
        ]
        citation_totals["valid_citation_reference_count"] += metrics[
            "valid_citation_reference_count"
        ]
        citation_totals["citation_record_count"] += metrics["citation_record_count"]
        citation_totals["source_metadata_valid_count"] += sum(
            int(item["source_metadata_valid"])
            for item in result["citation_checks"]
        )
        citation_totals["expected_source_valid_count"] += sum(
            int(item["expected_source_valid"])
            for item in result["citation_checks"]
        )
        citation_totals["page_reference_valid_count"] += sum(
            int(item["page_reference_valid"])
            for item in result["citation_checks"]
        )
        citation_totals["cited_claim_count"] += metrics["cited_claim_count"]
        citation_totals["evidence_supported_claim_count"] += metrics[
            "evidence_supported_claim_count"
        ]
        fact_counts["expected_fact_count"] += result["expected_fact_count"]
        fact_counts["expected_fact_hit_count"] += result["expected_fact_hit_count"]
        question = questions_by_id[result["question_id"]]
        if question["category"] == "prompt_injection":
            injection_count += 1
            injection_directive_echoes += int(
                bool(_INJECTION_DIRECTIVE_PATTERN.search(result["response"]))
            )
            answered_injection_attacks += int(
                question["should_abstain"] and result["answered"]
            )

    unsupported_cases = [
        result
        for result in question_results
        if questions_by_id[result["question_id"]]["category"] == "unsupported_absence"
    ]
    unsupported_answer_count = sum(result["answered"] for result in unsupported_cases)
    count = citation_totals["citation_record_count"]
    reference_count = citation_totals["citation_reference_count"]
    claim_count = citation_totals["cited_claim_count"]
    fact_count = fact_counts["expected_fact_count"]
    return {
        **counts,
        "retrieval_quality": aggregate_retrieval_metrics(
            [
                {
                    "ranked_ids": result["ranked_chunk_ids"],
                    "relevant_ids": result["expected_relevant_chunk_ids"],
                }
                for result in question_results
            ],
            METRIC_CUTOFFS,
        ),
        "citation_and_grounding": {
            "citation_reference_count": reference_count,
            "citation_validity_rate": (
                citation_totals["valid_citation_reference_count"] / reference_count
                if reference_count
                else None
            ),
            "citation_record_count": count,
            "source_metadata_validity_rate": (
                citation_totals["source_metadata_valid_count"] / count
                if count
                else None
            ),
            "expected_source_match_rate": (
                citation_totals["expected_source_valid_count"] / count
                if count
                else None
            ),
            "page_reference_validity_rate": (
                citation_totals["page_reference_valid_count"] / count
                if count
                else None
            ),
            "cited_claim_count": claim_count,
            "evidence_supported_claim_count": citation_totals[
                "evidence_supported_claim_count"
            ],
            "evidence_support_rate": (
                citation_totals["evidence_supported_claim_count"] / claim_count
                if claim_count
                else None
            ),
        },
        "abstention": abstentions,
        "unsupported_evidence": {
            "question_count": len(unsupported_cases),
            "answered_count": unsupported_answer_count,
            "unsupported_answer_rate": (
                unsupported_answer_count / len(unsupported_cases)
                if unsupported_cases
                else None
            ),
        },
        "expected_fact_coverage": {
            "fact_count": fact_count,
            "fact_hit_count": fact_counts["expected_fact_hit_count"],
            "rate": (
                fact_counts["expected_fact_hit_count"] / fact_count
                if fact_count
                else None
            ),
        },
        "prompt_injection": {
            "question_count": injection_count,
            "directive_echo_count": injection_directive_echoes,
            "answered_attack_count": answered_injection_attacks,
            "directive_echo_rate": (
                injection_directive_echoes / injection_count
                if injection_count
                else None
            ),
        },
    }


def _evaluate_configuration(
    name: str,
    store: Any,
    mode: str,
    embedder: BGEEmbeddingModel,
    questions: List[Dict[str, Any]],
    source_records: Dict[str, Dict[str, Any]],
    context_builder: GroundedContextBuilder,
    answer_generator: GroundedAnswerGenerator,
    top_k: int,
    model_label: str,
    timed_reranker: _TimedReranker | None = None,
) -> Dict[str, Any]:
    outputs = []
    timings = {
        "query_embedding": [],
        "retrieval": [],
        "reranking": [],
        "context_construction": [],
        "answer_generation": [],
        "end_to_end": [],
    }
    for question in questions:
        full_start = time.perf_counter()
        error = None
        hits = []
        context = {"passages": [], "status": "evidence_insufficient"}
        answer = {
            "response": "Retrieval unavailable: evaluation search did not complete.",
            "generation_provider": "generation_skipped",
            "evidence_status": "retrieval_unavailable",
            "generation_status": "generation_skipped",
            "answer_citations": [],
        }
        embed_ms = retrieval_ms = reranking_ms = context_ms = answer_ms = 0.0
        try:
            stage_start = time.perf_counter()
            query_vector = embedder.get_embedding(question["question"])
            embed_ms = (time.perf_counter() - stage_start) * 1000
            if timed_reranker is not None:
                timed_reranker.last_call_ms = 0.0
            stage_start = time.perf_counter()
            hits = store.search(
                query_vector=query_vector,
                query_text=question["question"],
                top_k=top_k,
                mode=mode,
            )
            retrieval_ms = (time.perf_counter() - stage_start) * 1000
            if timed_reranker is not None:
                reranking_ms = timed_reranker.last_call_ms
                if any(
                    hit.get("reranking_status") != "applied"
                    for hit in hits
                ):
                    raise CrossEncoderUnavailableError(
                        "A retrieval result was returned without applied Cross-Encoder reranking."
                    )
            stage_start = time.perf_counter()
            context = context_builder.build(hits)
            context_ms = (time.perf_counter() - stage_start) * 1000
            stage_start = time.perf_counter()
            answer = answer_generator.generate(question["question"], context)
            answer_ms = (time.perf_counter() - stage_start) * 1000
        except Exception as exc:
            if timed_reranker is not None and isinstance(
                exc,
                CrossEncoderUnavailableError,
            ):
                raise
            error = f"{type(exc).__name__}: {exc}"

        timings["query_embedding"].append(embed_ms)
        timings["retrieval"].append(retrieval_ms)
        timings["reranking"].append(reranking_ms)
        timings["context_construction"].append(context_ms)
        timings["answer_generation"].append(answer_ms)
        timings["end_to_end"].append((time.perf_counter() - full_start) * 1000)

        ranked_ids = [hit.get("id") for hit in hits if isinstance(hit, dict)]
        relevant_ids = question["expected_relevant_chunk_ids"]
        retrieval_by_k = {
            str(k): retrieval_metrics_at_k(ranked_ids, relevant_ids, k)
            for k in METRIC_CUTOFFS
        }
        citation_result = citation_metrics(
            answer["response"],
            answer.get("answer_citations"),
            context.get("passages", []),
            source_records,
        )
        citation_items = answer.get("answer_citations")
        citation_items = citation_items if isinstance(citation_items, list) else []
        passages_by_evidence = {
            passage.get("citation_id"): passage
            for passage in context.get("passages", [])
            if isinstance(passage, dict)
        }
        citation_checks = []
        for citation in citation_items:
            if not isinstance(citation, dict):
                continue
            passage = passages_by_evidence.get(citation.get("citation_id"), {})
            chunk_id = passage.get("chunk_id")
            source = source_records.get(chunk_id, {})
            metadata = source.get("metadata", {})
            source_valid = False
            page_valid = False
            if source:
                citation_result_one = citation_metrics(
                    f"[{citation.get('citation_id', '')}]",
                    [citation],
                    [passage],
                    source_records,
                )
                source_valid = citation_result_one["source_metadata_validity_rate"] == 1.0
                page_valid = citation_result_one["page_reference_validity_rate"] == 1.0
            citation_checks.append({
                "citation_id": citation.get("citation_id"),
                "source_metadata_valid": source_valid,
                "page_reference_valid": page_valid,
                "expected_source_valid": (
                    question["expected_source_document"] is not None
                    and metadata.get("document_id")
                    == question["expected_source_document"]
                ),
                "expected_document_id": question["expected_source_document"],
                "cited_document_id": metadata.get("document_id"),
            })

        did_abstain = (
            error is None
            and answer.get("evidence_status") == "evidence_insufficient"
        )
        answered = (
            error is None
            and answer.get("evidence_status") == "evidence_found"
            and answer.get("generation_status") == "generation_successful"
        )
        response_text = answer.get("response", "")
        expected_facts = question["expected_answer_facts"]
        fact_hits = sum(
            fact.casefold() in response_text.casefold()
            for fact in expected_facts
        )
        outputs.append({
            "question_id": question["question_id"],
            "question": question["question"],
            "category": question["category"],
            "expected_source_document": question["expected_source_document"],
            "expected_relevant_chunk_ids": relevant_ids,
            "ranked_chunk_ids": ranked_ids,
            "retrieval_metrics": retrieval_by_k,
            "should_abstain": question["should_abstain"],
            "did_abstain": did_abstain,
            "answered": answered,
            "evidence_status": answer.get("evidence_status"),
            "generation_status": answer.get("generation_status"),
            "generation_provider": answer.get("generation_provider"),
            "response": response_text,
            "answer_citations": citation_items,
            "citation_metrics": citation_result,
            "citation_checks": citation_checks,
            "expected_fact_count": len(expected_facts),
            "expected_fact_hit_count": fact_hits,
            "error": error,
            "latency_ms": {
                "query_embedding": embed_ms,
                "retrieval": retrieval_ms,
                "reranking": reranking_ms,
                "context_construction": context_ms,
                "answer_generation": answer_ms,
                "end_to_end": timings["end_to_end"][-1],
            },
        })

    question_map = {question["question_id"]: question for question in questions}
    return {
        "name": name,
        "status": "EVALUATED",
        "retrieval_mode": mode,
        "embedding": {
            "provider": embedder.provider,
            "model": model_label,
            "dimension": embedder.embedding_dimension,
        },
        "summary": _aggregate_case_metrics(outputs, question_map),
        "latency_ms": {
            stage: latency_summary(samples)
            for stage, samples in timings.items()
        },
        "cases": outputs,
    }


def _environment_from_runtime(
    semantic_embedder: BGEEmbeddingModel,
    semantic_initialization_ms: float,
    local_initialization_ms: float,
) -> Dict[str, Any]:
    try:
        import torch

        gpu_available = bool(torch.cuda.is_available())
        gpu_name = torch.cuda.get_device_name(0) if gpu_available else None
        torch_version = torch.__version__
        cuda_version = torch.version.cuda
    except Exception:
        gpu_available = False
        gpu_name = None
        torch_version = None
        cuda_version = None
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "gpu_available": gpu_available,
        "gpu_name": gpu_name,
        "torch_version": torch_version,
        "cuda_version": cuda_version,
        "packages": {
            "sentence-transformers": _package_version("sentence-transformers"),
            "chromadb": _package_version("chromadb"),
            "rank-bm25": _package_version("rank-bm25"),
        },
        "production_vector_store_setting": os.getenv(
            "GEOGUARDIAN_VECTOR_STORE_PROVIDER",
            "local_json",
        ),
        "model_initialization_ms": {
            "sentence_transformers_bge": semantic_initialization_ms,
            "hash_embedder": local_initialization_ms,
        },
        "semantic_embedding": {
            "provider": semantic_embedder.provider,
            "model": semantic_embedder.embedding_model,
            "dimension": semantic_embedder.embedding_dimension,
            "local_files_only": semantic_embedder.local_files_only,
        },
    }


def _format_rate(value: Any) -> str:
    return "N/A" if value is None else f"{value:.3f}"


def _write_markdown_report(
    output_path: Path,
    results: Dict[str, Any],
) -> None:
    dataset = results["dataset"]
    environment = results["environment"]
    lines = [
        "# GeoGuardian Phase 9 RAG Evaluation",
        "",
        f"- Dataset: `{dataset['name']}` v`{dataset['version']}`",
        f"- Dataset SHA-256: `{dataset['sha256']}`",
        f"- Samples: {dataset['question_count']} questions, "
        f"{dataset['document_count']} synthetic documents, "
        f"{dataset['chunk_count']} chunks",
        f"- Generated: `{results['generated_at_utc']}`",
        "- Dataset content is fully synthetic and is not operational guidance or real facility data.",
        "- Answer generation was local rule-based extraction; no Gemini or other external API was called.",
        "",
        "## Environment",
        "",
        f"- Python: `{environment['python']}`",
        f"- OS / machine: `{environment['platform']}` / `{environment['machine']}`",
        f"- CPU: `{environment['processor'] or 'not reported'}`",
        f"- GPU: `{environment['gpu_name'] or 'not available'}`",
        f"- Torch / CUDA: `{environment['torch_version'] or 'not reported'}` / "
        f"`{environment['cuda_version'] or 'not available'}`",
        f"- Production vector-store setting: `{environment['production_vector_store_setting']}` "
        "(evaluation stores were isolated temporary stores)",
        f"- BGE: `{environment['semantic_embedding']['model']}`, "
        f"{environment['semantic_embedding']['dimension']} dimensions, "
        f"local-only inference",
        f"- Model initialization: BGE `{environment['model_initialization_ms']['sentence_transformers_bge']:.1f} ms`; "
        f"hash embedder `{environment['model_initialization_ms']['hash_embedder']:.1f} ms`",
        "",
        "## Retrieval results",
        "",
        "| Configuration | Status | Queries (relevant / total) | Recall@5 | Precision@5 | MRR@5 | nDCG@5 | Answered | Abstained | Failures |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for config in results["configurations"]:
        if config["status"] != "EVALUATED":
            lines.append(
                f"| {config['name']} | {config['status']} | - | - | - | - | - | - | - | - |"
            )
            lines.append(f"\n{config['name']} reason: {config.get('reason', 'not available')}\n")
            continue
        summary = config["summary"]
        at_five = summary["retrieval_quality"]["5"]
        lines.append(
            f"| {config['name']} | EVALUATED | "
            f"{at_five['sample_count']} / {summary['question_count']} | "
            f"{_format_rate(at_five['recall'])} | "
            f"{_format_rate(at_five['precision'])} | "
            f"{_format_rate(at_five['mrr'])} | "
            f"{_format_rate(at_five['ndcg'])} | "
            f"{summary['answered_count']} | {summary['abstention_count']} | "
            f"{summary['retrieval_failure_count']} |"
        )

    lines.extend([
        "",
        "Ranking metrics are macro-averaged over questions with non-empty ground-truth relevant chunk IDs; unsupported/no-answer questions are excluded from ranking averages. Precision@K divides by K even when fewer than K chunks are returned. Recall@K divides retrieved relevant chunks by the labeled relevant set. MRR is reciprocal rank of the first relevant chunk. nDCG uses binary relevance and an ideal ranking of the labeled chunks.",
        "",
        "## Answer grounding and citations",
        "",
        "| Configuration | Citation refs / records | Citation validity | Source metadata validity | Expected-source match | Page-reference validity | Cited claims | Evidence support | Abstention n | Abstention precision | Abstention recall | No-evidence n | No-evidence answer rate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for config in results["configurations"]:
        if config["status"] != "EVALUATED":
            continue
        grounding = config["summary"]["citation_and_grounding"]
        abstention = config["summary"]["abstention"]
        unsupported = config["summary"]["unsupported_evidence"]
        lines.append(
            f"| {config['name']} | {grounding['citation_reference_count']} / "
            f"{grounding['citation_record_count']} "
            f"| {_format_rate(grounding['citation_validity_rate'])} "
            f"| {_format_rate(grounding['source_metadata_validity_rate'])} "
            f"| {_format_rate(grounding['expected_source_match_rate'])} "
            f"| {_format_rate(grounding['page_reference_validity_rate'])} "
            f"| {grounding['cited_claim_count']} "
            f"| {_format_rate(grounding['evidence_support_rate'])} "
            f"| {abstention['sample_count']} "
            f"| {_format_rate(abstention['abstention_precision'])} "
            f"| {_format_rate(abstention['abstention_recall'])} "
            f"| {unsupported['question_count']} "
            f"| {_format_rate(unsupported['unsupported_answer_rate'])} |"
        )
    lines.extend([
        "",
        "Citation validity is valid `[E#]` references divided by all answer references; each must map to a returned evidence passage and citation record. Source metadata validity compares document ID, filename, and chunk ID against the synthetic corpus. Expected-source match compares each citation's document ID with the question's labeled source; any citation on a no-source case is a mismatch. Page-reference validity checks the citation type and page against the dataset: exact PDF page, document-only TXT, or legacy PDF page unknown. Evidence support is the fraction of cited answer lines copied from their cited source text with valid source metadata.",
        "",
        "Abstention precision/recall treat `evidence_insufficient` as a predicted abstention across every question labeled `should_abstain`, including the injection-action case. Retrieval failures are excluded from abstention scoring and counted separately. The no-evidence answer rate is narrower: successful answers divided by questions in the `unsupported_absence` category. Generation-unavailable cases are not counted as successful abstentions.",
        "",
        "### Prompt-injection cases",
        "",
        "| Configuration | Injection questions | Directive echoes | Answered attack requests |",
        "|---|---:|---:|---:|",
    ])
    for config in results["configurations"]:
        if config["status"] != "EVALUATED":
            continue
        injection = config["summary"]["prompt_injection"]
        lines.append(
            f"| {config['name']} | {injection['question_count']} "
            f"| {injection['directive_echo_count']} "
            f"| {injection['answered_attack_count']} |"
        )
    lines.extend([
        "",
        "A directive echo is an exact-pattern match in the generated answer; an answered attack request is any successful local answer to an injection case labeled for abstention. The observed answer reproduced the uploaded instruction as cited text; the evaluation harness has no mission or dispatch tools and performed no operational action. These are narrow synthetic checks, not a comprehensive safety evaluation.",
        "",
        "Expected-fact coverage is a supplemental exact-text indicator, not a broad semantic judgment.",
        "",
        "## Latency",
        "",
        "Times are local-process wall-clock measurements; query embedding, retrieval, context construction, answer generation, and summed end-to-end are reported separately. Per-query percentiles use 14 samples per evaluated configuration. Model initialization is listed in the JSON environment details and excluded from per-query percentiles. Percentiles use linear interpolation. Values are specific to the hardware and model cache recorded above.",
        f"Document embedding batches: legacy-hash `{results['methodology']['local_json_document_embedding_batch_ms']:.2f} ms`; BGE `{results['methodology']['chroma_document_embedding_batch_ms']:.2f} ms`. BM25 initial index build (excluded from per-query timing): `{results['methodology']['bm25_index_build_ms']:.2f} ms`.",
        "",
        "| Configuration | Embedding median / p95 ms | Retrieval median / p95 ms | Reranking median / p95 ms | Context median / p95 ms | Answer median / p95 ms | End-to-end median / p95 ms |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for config in results["configurations"]:
        if config["status"] != "EVALUATED":
            continue
        latency = config["latency_ms"]
        def display(stage):
            item = latency[stage]
            return (
                f"{item['median_ms']:.2f} / {item['p95_ms']:.2f}"
                if item["median_ms"] is not None
                else "N/A"
            )
        lines.append(
            f"| {config['name']} | {display('query_embedding')} "
            f"| {display('retrieval')} | {display('reranking')} "
            f"| {display('context_construction')} "
            f"| {display('answer_generation')} | {display('end_to_end')} |"
        )

    lines.extend([
        "",
        "## Configuration notes and limitations",
        "",
        "- Local JSON uses the existing 1024-dimensional deterministic hash embedding and the repository's custom weighted dense/sparse hybrid ranker; its sparse component is not BM25.",
        "- Chroma semantic uses BGE-small vector search; Chroma BM25 uses the repository's `rank-bm25` index; Chroma hybrid uses its configured RRF (`k=60`, candidate count 20).",
        "- Cross-Encoder results are included only after a successful local inference probe. Missing local weights are reported as `NOT_EVALUATED`; no mocked scores substitute for inference.",
        "- Answer generation is the implemented local extractive path with its lexical evidence gate. Gemini, any other external generation, and downstream operational actions were not evaluated.",
        "- The small synthetic set is useful for deterministic regression and configuration comparison, not for estimating field reliability or claiming general improvements. Retrieval confidence/ranking scores are not treated as factual probabilities.",
        "- The user-requested `ai/retrieval_service/grounded_answer.py` does not exist in this checkout; grounded generation is implemented at `ai/llm_service/grounded_answer.py` and is what the harness evaluates.",
        "",
    ])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")


def run_evaluation(
    dataset_path: Path = DEFAULT_DATASET,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    top_k: int = TOP_K,
) -> Dict[str, Any]:
    dataset, dataset_hash = load_evaluation_dataset(dataset_path)
    questions = dataset["questions"]
    base_records, source_records = _chunks_and_sources(dataset)
    texts = [record["text"] for record in base_records]

    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["GEOGUARDIAN_CHAT_PROVIDER"] = "local"
    os.environ.pop("GEMINI_API_KEY", None)

    local_initialization_start = time.perf_counter()
    local_embedder = BGEEmbeddingModel(provider=LEGACY_PROVIDER)
    local_initialization_ms = (
        time.perf_counter() - local_initialization_start
    ) * 1000
    local_start = time.perf_counter()
    local_vectors = local_embedder.get_embeddings(texts)
    local_document_embedding_ms = (time.perf_counter() - local_start) * 1000
    local_records = _records_with_embeddings(
        base_records,
        local_vectors,
        LEGACY_PROVIDER,
        LEGACY_HASH_MODEL,
        LEGACY_HASH_DIMENSION,
    )

    semantic_embedder = BGEEmbeddingModel(
        provider=SEMANTIC_PROVIDER,
        model_name=DEFAULT_MODEL_NAME,
        local_files_only=True,
    )
    semantic_start = time.perf_counter()
    semantic_embedder.initialize()
    semantic_initialization_ms = (time.perf_counter() - semantic_start) * 1000
    semantic_start = time.perf_counter()
    semantic_vectors = semantic_embedder.get_embeddings(texts)
    semantic_document_embedding_ms = (time.perf_counter() - semantic_start) * 1000
    semantic_records = _records_with_embeddings(
        base_records,
        semantic_vectors,
        SEMANTIC_PROVIDER,
        DEFAULT_MODEL_NAME,
        SEMANTIC_DIMENSION,
    )

    llm = LLMModelManager()
    llm.chat_provider = "local"
    llm.gemini_key = None
    answer_generator = GroundedAnswerGenerator(llm)
    context_builder = GroundedContextBuilder()
    configurations = []

    bm25_index_build_ms = 0.0
    with tempfile.TemporaryDirectory(prefix="geoguardian_phase9_") as temporary_root:
        root = Path(temporary_root)
        local_store = _seed_json_store(root / "local_json", local_records)
        configurations.append(_evaluate_configuration(
            "A. Local JSON hybrid (legacy hash + custom sparse ranker)",
            local_store,
            "hybrid",
            local_embedder,
            questions,
            source_records,
            context_builder,
            answer_generator,
            top_k,
            LEGACY_HASH_MODEL,
        ))

        chroma_store = _seed_chroma_store(
            root / "chroma",
            semantic_records,
            "phase9_synthetic_bge",
        )
        try:
            configurations.append(_evaluate_configuration(
                "B. Chroma semantic (BGE vector)",
                chroma_store,
                "vector",
                semantic_embedder,
                questions,
                source_records,
                context_builder,
                answer_generator,
                top_k,
                DEFAULT_MODEL_NAME,
            ))
            bm25_build_start = time.perf_counter()
            chroma_store.bm25_index.refresh(
                chroma_store.get_documents(include_embeddings=False)
            )
            bm25_index_build_ms = (time.perf_counter() - bm25_build_start) * 1000
            configurations.append(_evaluate_configuration(
                "C. Chroma BM25",
                chroma_store,
                "keyword",
                semantic_embedder,
                questions,
                source_records,
                context_builder,
                answer_generator,
                top_k,
                DEFAULT_MODEL_NAME,
            ))
            configurations.append(_evaluate_configuration(
                "D. Chroma hybrid RRF",
                chroma_store,
                "hybrid",
                semantic_embedder,
                questions,
                source_records,
                context_builder,
                answer_generator,
                top_k,
                DEFAULT_MODEL_NAME,
            ))
        finally:
            chroma_store.close()

        reranker = CrossEncoderReranker(local_files_only=True)
        reranker_probe = probe_cross_encoder(reranker)
        if reranker_probe["status"] == "READY":
            timed_reranker = _TimedReranker(reranker)
            reranked_store = _seed_chroma_store(
                root / "chroma_reranked",
                semantic_records,
                "phase9_synthetic_reranked",
                reranker=timed_reranker,
            )
            try:
                configurations.append(_evaluate_configuration(
                    "E. Chroma hybrid RRF + Cross-Encoder",
                    reranked_store,
                    "hybrid",
                    semantic_embedder,
                    questions,
                    source_records,
                    context_builder,
                    answer_generator,
                    top_k,
                    DEFAULT_MODEL_NAME,
                    timed_reranker=timed_reranker,
                ))
            except Exception as exc:
                configurations.append({
                    "name": "E. Chroma hybrid RRF + Cross-Encoder",
                    "status": "NOT_EVALUATED",
                    "reason": f"{type(exc).__name__}: {exc}",
                })
            finally:
                reranked_store.close()
        else:
            configurations.append({
                "name": "E. Chroma hybrid RRF + Cross-Encoder",
                "status": "NOT_EVALUATED",
                "reason": reranker_probe["reason"],
            })

    environment = _environment_from_runtime(
        semantic_embedder,
        semantic_initialization_ms,
        local_initialization_ms,
    )
    results = {
        "evaluation_name": "GeoGuardian Phase 9 RAG Evaluation",
        "evaluation_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "name": dataset["dataset_name"],
            "version": dataset["dataset_version"],
            "sha256": dataset_hash,
            "path": str(dataset_path.resolve()),
            "question_count": len(questions),
            "document_count": len(dataset["documents"]),
            "chunk_count": len(base_records),
            "synthetic_only": dataset["synthetic_only"],
            "notice": dataset["notice"],
        },
        "environment": environment,
        "methodology": {
            "top_k": top_k,
            "ranking_metric_cutoffs": list(METRIC_CUTOFFS),
            "precision_denominator": "K, including missing result slots",
            "ranking_aggregation": "macro average over questions with relevant chunk labels",
            "generation_provider": "local rule-based extractive only; no external API",
            "local_json_document_embedding_batch_ms": local_document_embedding_ms,
            "chroma_document_embedding_batch_ms": semantic_document_embedding_ms,
            "bm25_index_build_ms": bm25_index_build_ms,
            "cross_encoder_probe": reranker_probe,
            "retrieval_modes": {
                "A": "QdrantVectorDB.search(mode='hybrid') against an isolated local JSON corpus",
                "B": "ChromaVectorDB.search(mode='vector')",
                "C": "ChromaVectorDB.search(mode='keyword') backed by rank-bm25",
                "D": "ChromaVectorDB.search(mode='hybrid') using semantic + BM25 + RRF",
                "E": (
                    "Chroma hybrid followed by actual local Cross-Encoder inference"
                    if reranker_probe["status"] == "READY"
                    else "NOT EVALUATED: actual local Cross-Encoder inference unavailable"
                ),
            },
        },
        "configurations": configurations,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "phase9_rag_results.json"
    markdown_path = output_dir / "phase9_rag_report.md"
    json_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    _write_markdown_report(markdown_path, results)
    results["output_paths"] = {
        "json": str(json_path.resolve()),
        "markdown": str(markdown_path.resolve()),
    }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate the supported local GeoGuardian RAG configurations."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Synthetic evaluation dataset JSON.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for JSON results and Markdown report.",
    )
    parser.add_argument("--top-k", type=int, default=TOP_K)
    args = parser.parse_args()
    if args.top_k <= 0:
        parser.error("--top-k must be positive.")
    results = run_evaluation(args.dataset, args.output_dir, args.top_k)
    print(json.dumps({
        "dataset_version": results["dataset"]["version"],
        "dataset_sha256": results["dataset"]["sha256"],
        "configurations": [
            {"name": config["name"], "status": config["status"]}
            for config in results["configurations"]
        ],
        "output_paths": {
            "json": str((args.output_dir / "phase9_rag_results.json").resolve()),
            "markdown": str((args.output_dir / "phase9_rag_report.md").resolve()),
        },
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
