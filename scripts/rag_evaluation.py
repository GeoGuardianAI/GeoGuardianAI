import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


_CITATION_PATTERN = re.compile(r"\[(E\d+)\]")


def load_evaluation_dataset(path: str | Path) -> tuple[Dict[str, Any], str]:
    dataset_path = Path(path)
    raw_bytes = dataset_path.read_bytes()
    try:
        dataset = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Evaluation dataset is not valid UTF-8 JSON: {exc}") from exc
    validate_evaluation_dataset(dataset)
    return dataset, hashlib.sha256(raw_bytes).hexdigest()


def validate_evaluation_dataset(dataset: Any) -> None:
    if not isinstance(dataset, dict):
        raise ValueError("Evaluation dataset must be a JSON object.")
    if not isinstance(dataset.get("dataset_version"), str) or not dataset["dataset_version"]:
        raise ValueError("Evaluation dataset requires a non-empty dataset_version.")
    if not isinstance(dataset.get("dataset_name"), str) or not dataset["dataset_name"].strip():
        raise ValueError("Evaluation dataset requires a non-empty dataset_name.")
    if dataset.get("synthetic_only") is not True:
        raise ValueError("Evaluation dataset must explicitly declare synthetic_only=true.")
    documents = dataset.get("documents")
    questions = dataset.get("questions")
    if not isinstance(documents, list) or not documents:
        raise ValueError("Evaluation dataset requires a non-empty documents list.")
    if not isinstance(questions, list) or not questions:
        raise ValueError("Evaluation dataset requires a non-empty questions list.")

    documents_by_id = {}
    chunks_by_id = {}
    for document_index, document in enumerate(documents):
        if not isinstance(document, dict):
            raise ValueError(f"Document at index {document_index} must be an object.")
        document_id = document.get("document_id")
        filename = document.get("filename")
        document_format = document.get("format")
        chunks = document.get("chunks")
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f"Document at index {document_index} has no document_id.")
        if document_id in documents_by_id:
            raise ValueError(f"Duplicate document_id '{document_id}'.")
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError(f"Document '{document_id}' has no filename.")
        if document_format not in {"pdf", "txt"}:
            raise ValueError(f"Document '{document_id}' format must be pdf or txt.")
        if not isinstance(chunks, list) or not chunks:
            raise ValueError(f"Document '{document_id}' requires at least one chunk.")
        documents_by_id[document_id] = document

        for chunk_index, chunk in enumerate(chunks):
            if not isinstance(chunk, dict):
                raise ValueError(
                    f"Chunk at index {chunk_index} in '{document_id}' must be an object."
                )
            chunk_id = chunk.get("chunk_id")
            text = chunk.get("text")
            chunk_index_value = chunk.get("chunk_index")
            if not isinstance(chunk_id, str) or not chunk_id.strip():
                raise ValueError(f"Chunk in '{document_id}' has no chunk_id.")
            if chunk_id in chunks_by_id:
                raise ValueError(f"Duplicate chunk_id '{chunk_id}'.")
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"Chunk '{chunk_id}' requires non-empty text.")
            if (
                isinstance(chunk_index_value, bool)
                or not isinstance(chunk_index_value, int)
                or chunk_index_value < 0
            ):
                raise ValueError(
                    f"Chunk '{chunk_id}' requires a non-negative integer chunk_index."
                )
            page_number = chunk.get("page_number")
            page_status = chunk.get("page_status")
            if document_format == "txt":
                if page_number is not None or page_status != "document_only":
                    raise ValueError(
                        f"TXT chunk '{chunk_id}' must be document-only with no page."
                    )
            elif page_number is not None:
                if (
                    isinstance(page_number, bool)
                    or not isinstance(page_number, int)
                    or page_number <= 0
                    or page_status != "known"
                ):
                    raise ValueError(
                        f"PDF chunk '{chunk_id}' has invalid known-page metadata."
                    )
            elif page_status != "legacy_page_unknown":
                raise ValueError(
                    f"PDF chunk '{chunk_id}' without a page must be explicitly legacy unknown."
                )
            chunks_by_id[chunk_id] = document_id

    question_ids = set()
    for question_index, question in enumerate(questions):
        if not isinstance(question, dict):
            raise ValueError(f"Question at index {question_index} must be an object.")
        question_id = question.get("question_id")
        text = question.get("question")
        source_id = question.get("expected_source_document")
        relevant_ids = question.get("expected_relevant_chunk_ids")
        facts = question.get("expected_answer_facts")
        if not isinstance(question_id, str) or not question_id.strip():
            raise ValueError(f"Question at index {question_index} has no question_id.")
        if question_id in question_ids:
            raise ValueError(f"Duplicate question_id '{question_id}'.")
        question_ids.add(question_id)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Question '{question_id}' requires non-empty question text.")
        if (
            "expected_source_document" not in question
            or (
                source_id is not None
                and (not isinstance(source_id, str) or not source_id.strip())
            )
        ):
            raise ValueError(
                f"Question '{question_id}' requires expected_source_document "
                "(a document ID or null)."
            )
        if source_id is not None and source_id not in documents_by_id:
            raise ValueError(
                f"Question '{question_id}' references missing source '{source_id}'."
            )
        if not isinstance(relevant_ids, list) or any(
            not isinstance(chunk_id, str) for chunk_id in relevant_ids
        ):
            raise ValueError(
                f"Question '{question_id}' requires expected_relevant_chunk_ids."
            )
        if len(set(relevant_ids)) != len(relevant_ids):
            raise ValueError(f"Question '{question_id}' has duplicate relevant chunk IDs.")
        for chunk_id in relevant_ids:
            if chunk_id not in chunks_by_id:
                raise ValueError(
                    f"Question '{question_id}' references missing chunk '{chunk_id}'."
                )
            if source_id is None or chunks_by_id[chunk_id] != source_id:
                raise ValueError(
                    f"Question '{question_id}' relevant chunk '{chunk_id}' "
                    "does not belong to its expected source document."
                )
        if source_id is not None and not relevant_ids:
            raise ValueError(
                f"Question '{question_id}' has a source document but no relevant chunks."
            )
        if not isinstance(facts, list) or any(
            not isinstance(fact, str) or not fact.strip()
            for fact in facts
        ):
            raise ValueError(
                f"Question '{question_id}' requires expected_answer_facts strings."
            )
        if not isinstance(question.get("should_abstain"), bool):
            raise ValueError(f"Question '{question_id}' requires boolean should_abstain.")
        if not isinstance(question.get("category"), str) or not question["category"].strip():
            raise ValueError(f"Question '{question_id}' requires a category.")


def _unique_ranked_ids(ranked_ids: Sequence[str]) -> List[str]:
    if not isinstance(ranked_ids, (list, tuple)):
        raise ValueError("ranked_ids must be a list or tuple of chunk IDs.")
    unique_ids = []
    seen = set()
    for chunk_id in ranked_ids:
        if not isinstance(chunk_id, str):
            raise ValueError("ranked_ids may only contain strings.")
        if chunk_id not in seen:
            seen.add(chunk_id)
            unique_ids.append(chunk_id)
    return unique_ids


def retrieval_metrics_at_k(
    ranked_ids: Sequence[str],
    relevant_ids: Sequence[str],
    k: int,
) -> Dict[str, Optional[float] | int]:
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        raise ValueError("k must be a positive integer.")
    if not isinstance(relevant_ids, (list, tuple)) or any(
        not isinstance(chunk_id, str) for chunk_id in relevant_ids
    ):
        raise ValueError("relevant_ids must be a list or tuple of chunk IDs.")
    relevant = set(relevant_ids)
    ranked = _unique_ranked_ids(ranked_ids)
    if not relevant:
        return {
            "precision": None,
            "recall": None,
            "mrr": None,
            "ndcg": None,
            "relevant_count": 0,
            "retrieved_relevant_count": 0,
        }

    top_k = ranked[:k]
    relevant_ranks = [
        rank
        for rank, chunk_id in enumerate(top_k, start=1)
        if chunk_id in relevant
    ]
    precision = len(relevant_ranks) / k
    recall = len(relevant_ranks) / len(relevant)
    mrr = 1.0 / relevant_ranks[0] if relevant_ranks else 0.0
    dcg = sum(1.0 / math.log2(rank + 1) for rank in relevant_ranks)
    ideal_count = min(len(relevant), k)
    ideal_dcg = sum(
        1.0 / math.log2(rank + 1)
        for rank in range(1, ideal_count + 1)
    )
    ndcg = dcg / ideal_dcg if ideal_dcg else 0.0
    return {
        "precision": precision,
        "recall": recall,
        "mrr": mrr,
        "ndcg": ndcg,
        "relevant_count": len(relevant),
        "retrieved_relevant_count": len(relevant_ranks),
    }


def aggregate_retrieval_metrics(
    question_results: Sequence[Dict[str, Any]],
    cutoffs: Sequence[int],
) -> Dict[str, Any]:
    if not isinstance(question_results, (list, tuple)):
        raise ValueError("question_results must be a list or tuple.")
    aggregate = {}
    for k in cutoffs:
        rows = [
            retrieval_metrics_at_k(
                result["ranked_ids"],
                result["relevant_ids"],
                k,
            )
            for result in question_results
            if result.get("relevant_ids")
        ]
        aggregate[str(k)] = {
            "sample_count": len(rows),
            **{
                metric: (
                    sum(row[metric] for row in rows) / len(rows)
                    if rows
                    else None
                )
                for metric in ("precision", "recall", "mrr", "ndcg")
            },
        }
    return aggregate


def _normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _record_citation_metadata_is_valid(
    citation: Dict[str, Any],
    passage: Dict[str, Any],
    source_record: Optional[Dict[str, Any]],
) -> tuple[bool, bool, bool]:
    if source_record is None:
        return False, False, False
    metadata = source_record["metadata"]
    source_matches = (
        citation.get("document_id") == metadata.get("document_id")
        and citation.get("filename") == metadata.get("filename")
        and citation.get("chunk_id") == metadata.get("chunk_id")
        and passage.get("document_id") == metadata.get("document_id")
        and passage.get("filename") == metadata.get("filename")
        and passage.get("chunk_id") == metadata.get("chunk_id")
    )
    if source_record["format"] == "txt":
        expected_type = "document_only"
        expected_page = None
    elif metadata.get("page_number") is not None:
        expected_type = "exact_pdf_page"
        expected_page = metadata["page_number"]
    else:
        expected_type = "legacy_page_unknown"
        expected_page = None
    page_matches = (
        citation.get("citation_type") == expected_type
        and citation.get("page_number") == expected_page
        and passage.get("citation_type") == expected_type
        and passage.get("page_number") == expected_page
    )
    return source_matches and page_matches, source_matches, page_matches


def citation_metrics(
    response: str,
    answer_citations: Any,
    passages: Sequence[Dict[str, Any]],
    source_records: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(response, str):
        raise ValueError("response must be a string.")
    if not isinstance(passages, (list, tuple)):
        raise ValueError("passages must be a list or tuple.")
    citations = answer_citations if isinstance(answer_citations, list) else []
    citation_records = [
        item for item in citations if isinstance(item, dict)
    ]
    citations_by_id = {
        item.get("citation_id"): item
        for item in citation_records
        if isinstance(item.get("citation_id"), str)
    }
    passages_by_id = {
        item.get("citation_id"): item
        for item in passages
        if isinstance(item, dict) and isinstance(item.get("citation_id"), str)
    }
    references = _CITATION_PATTERN.findall(response)
    citation_checks = {}
    source_valid_count = 0
    page_valid_count = 0
    for citation in citation_records:
        citation_id = citation.get("citation_id")
        passage = passages_by_id.get(citation_id)
        chunk_id = passage.get("chunk_id") if passage else None
        record = source_records.get(chunk_id) if isinstance(chunk_id, str) else None
        valid, source_valid, page_valid = _record_citation_metadata_is_valid(
            citation,
            passage or {},
            record,
        )
        citation_checks[citation_id] = valid
        source_valid_count += int(source_valid)
        page_valid_count += int(page_valid)

    valid_reference_count = sum(
        int(
            reference_id in citation_checks
            and citation_checks[reference_id]
            and reference_id in passages_by_id
        )
        for reference_id in references
    )
    claim_lines = []
    for line in response.splitlines():
        line_references = _CITATION_PATTERN.findall(line)
        if not line_references:
            continue
        claim = _normalize_text(_CITATION_PATTERN.sub("", line).lstrip("-*• "))
        if claim:
            claim_lines.append((claim, line_references))

    supported_claim_count = 0
    for claim, line_references in claim_lines:
        cited_sources = [
            (
                reference_id,
                _normalize_text(passages_by_id[reference_id].get("source_text", "")),
            )
            for reference_id in line_references
            if reference_id in passages_by_id
            and isinstance(passages_by_id[reference_id].get("source_text"), str)
        ]
        supported_claim_count += int(any(
            claim in source
            and citation_checks.get(reference_id, False)
            for reference_id, source in cited_sources
        ))

    citation_record_count = len(citation_records)
    reference_count = len(references)
    claim_count = len(claim_lines)
    return {
        "citation_reference_count": reference_count,
        "valid_citation_reference_count": valid_reference_count,
        "citation_validity_rate": (
            valid_reference_count / reference_count if reference_count else None
        ),
        "citation_record_count": citation_record_count,
        "source_metadata_validity_rate": (
            source_valid_count / citation_record_count
            if citation_record_count
            else None
        ),
        "page_reference_validity_rate": (
            page_valid_count / citation_record_count
            if citation_record_count
            else None
        ),
        "cited_claim_count": claim_count,
        "evidence_supported_claim_count": supported_claim_count,
        "evidence_support_rate": (
            supported_claim_count / claim_count if claim_count else None
        ),
    }


def abstention_metrics(
    should_abstain: Sequence[bool],
    did_abstain: Sequence[bool],
    produced_answer: Sequence[bool],
) -> Dict[str, Any]:
    if not (
        isinstance(should_abstain, (list, tuple))
        and isinstance(did_abstain, (list, tuple))
        and isinstance(produced_answer, (list, tuple))
        and len(should_abstain) == len(did_abstain) == len(produced_answer)
    ):
        raise ValueError("Abstention inputs must be equally sized sequences.")
    if any(
        not isinstance(value, bool)
        for values in (should_abstain, did_abstain, produced_answer)
        for value in values
    ):
        raise ValueError("Abstention inputs must contain booleans.")

    true_positive = sum(
        expected and predicted
        for expected, predicted in zip(should_abstain, did_abstain)
    )
    false_positive = sum(
        not expected and predicted
        for expected, predicted in zip(should_abstain, did_abstain)
    )
    false_negative = sum(
        expected and not predicted
        for expected, predicted in zip(should_abstain, did_abstain)
    )
    expected_abstention_count = sum(should_abstain)
    answers_when_abstention_expected = sum(
        expected and answered
        for expected, answered in zip(should_abstain, produced_answer)
    )
    return {
        "sample_count": len(should_abstain),
        "expected_abstention_count": expected_abstention_count,
        "predicted_abstention_count": sum(did_abstain),
        "correct_abstention_count": true_positive,
        "abstention_precision": (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else None
        ),
        "abstention_recall": (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else None
        ),
        "answered_when_abstention_expected_count": answers_when_abstention_expected,
        "answered_when_abstention_expected_rate": (
            answers_when_abstention_expected / expected_abstention_count
            if expected_abstention_count
            else None
        ),
    }


def latency_summary(samples_ms: Iterable[float]) -> Dict[str, Any]:
    values = sorted(float(value) for value in samples_ms)
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("Latency samples must be finite and non-negative.")
    if not values:
        return {"sample_count": 0, "median_ms": None, "p95_ms": None}

    def percentile(fraction: float) -> float:
        position = (len(values) - 1) * fraction
        lower = math.floor(position)
        upper = math.ceil(position)
        if lower == upper:
            return values[lower]
        weight = position - lower
        return values[lower] * (1.0 - weight) + values[upper] * weight

    middle = len(values) // 2
    median = (
        values[middle]
        if len(values) % 2
        else (values[middle - 1] + values[middle]) / 2.0
    )
    return {
        "sample_count": len(values),
        "median_ms": median,
        "p95_ms": percentile(0.95),
    }


def probe_cross_encoder(reranker: Any) -> Dict[str, Any]:
    from ai.retrieval_service.cross_encoder import CrossEncoderUnavailableError

    candidate = {
        "id": "phase9_probe_chunk",
        "text": "Synthetic evaluation probe passage.",
        "metadata": {"document_id": "phase9_probe"},
    }
    try:
        scores = reranker.rerank(
            "synthetic evaluation probe",
            [candidate],
            top_k=1,
        )
    except CrossEncoderUnavailableError as exc:
        return {
            "status": "NOT_EVALUATED",
            "reason": f"{type(exc).__name__}: {exc}",
        }
    if (
        not isinstance(scores, list)
        or len(scores) != 1
        or scores[0].get("id") != candidate["id"]
        or not isinstance(scores[0].get("cross_encoder_score"), (int, float))
        or isinstance(scores[0].get("cross_encoder_score"), bool)
        or not math.isfinite(float(scores[0]["cross_encoder_score"]))
    ):
        return {
            "status": "NOT_EVALUATED",
            "reason": "Cross-Encoder probe returned an invalid score result.",
        }
    return {
        "status": "READY",
        "model": getattr(reranker, "model_name", None),
        "provider": getattr(reranker, "provider", None),
    }
