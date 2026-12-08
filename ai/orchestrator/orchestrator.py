import time
import os
import re
import unicodedata
import logging
from typing import Dict, Any, List, Optional
from ai.guardrails.input_guard import SafetyGuardrails
from ai.cache.query_cache import QueryCache
from ai.vector_service.qdrant import QdrantVectorDB
from ai.vector_service.knowledge_graph import DisasterKnowledgeGraph
from ai.embedding_service.bge import (
    BGEEmbeddingModel,
    EmbeddingStoreCompatibilityError,
    SEMANTIC_PROVIDER,
)
from ai.retrieval_service.retriever import SOPRetriever
from ai.retrieval_service.context_builder import GroundedContextBuilder
from ai.llm_service.grounded_answer import GroundedAnswerGenerator
from ai.vector_service.chroma import (
    MIGRATION_MANIFEST_NAME,
    ChromaVectorDB,
    resolve_persist_directory,
)
from ai.retrieval_service.explainability import ExplainableAILogger
from ai.llm_service.llama import LLMModelManager
from ai.evaluation.evaluation import RAGEvaluator
from ai.agents.document_agent import DocumentAgent
from ai.agents.report_agent import ReportAgent
from ai.translation_service.nllb import NLLBTranslator
from ai.memory_service.conversation import ConversationMemoryManager
from ai.reasoning import ReasoningEngine

logger = logging.getLogger(__name__)


class GeoGuardianOrchestrator:
    def __init__(self, preload_knowledge_base: bool = False):
        if not isinstance(preload_knowledge_base, bool):
            raise ValueError("preload_knowledge_base must be a boolean.")
        vector_database_path = os.getenv(
            "GEOGUARDIAN_VECTOR_DATABASE_PATH",
            "database",
        )
        if not vector_database_path.strip():
            raise ValueError("GEOGUARDIAN_VECTOR_DATABASE_PATH must not be empty.")
        vector_store_provider = os.getenv(
            "GEOGUARDIAN_VECTOR_STORE_PROVIDER",
            "local_json",
        ).strip().casefold()
        self.embedder = BGEEmbeddingModel()
        if vector_store_provider == "local_json":
            self.db = QdrantVectorDB(vector_database_path)
            if self.embedder.embedding_dimension != self.db.VECTOR_SIZE:
                raise EmbeddingStoreCompatibilityError(
                    f"Configured embedding provider "
                    f"'{self.embedder.configured_provider}' produces "
                    f"{self.embedder.embedding_dimension}-dimensional vectors, but "
                    f"the active JSON vector store requires {self.db.VECTOR_SIZE}. "
                    "Keep GEOGUARDIAN_EMBEDDING_PROVIDER=hash_fallback until Phase 3 "
                    "migrates the vector store and validates ChromaDB."
                )
        elif vector_store_provider == "chromadb":
            migration_mode = os.getenv(
                "GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE",
                "pending",
            ).strip().casefold()
            if migration_mode != "validated":
                raise EmbeddingStoreCompatibilityError(
                    "ChromaDB activation is blocked while "
                    "GEOGUARDIAN_VECTOR_STORE_MIGRATION_MODE is not 'validated'."
                )
            if self.embedder.configured_provider != SEMANTIC_PROVIDER:
                raise EmbeddingStoreCompatibilityError(
                    "ChromaDB activation requires "
                    "GEOGUARDIAN_EMBEDDING_PROVIDER=sentence_transformers."
                )
            try:
                configured_dimension = int(
                    os.getenv("GEOGUARDIAN_EMBEDDING_DIMENSION", "384")
                )
            except ValueError as exc:
                raise ValueError(
                    "GEOGUARDIAN_EMBEDDING_DIMENSION must be a positive integer."
                ) from exc
            if configured_dimension != self.embedder.embedding_dimension:
                raise EmbeddingStoreCompatibilityError(
                    "Configured ChromaDB dimension does not match the semantic model."
                )
            persist_directory = resolve_persist_directory()
            if not (persist_directory / MIGRATION_MANIFEST_NAME).is_file():
                raise EmbeddingStoreCompatibilityError(
                    "ChromaDB activation is blocked because the migration manifest "
                    "is missing. Run the migration utility with --execute after "
                    "provisioning the cached BGE-small model."
                )
            probe_vector = self.embedder.get_embedding(
                "GeoGuardian local vector-store activation check."
            )
            if (
                self.embedder.provider != SEMANTIC_PROVIDER
                or len(probe_vector) != self.embedder.embedding_dimension
            ):
                raise EmbeddingStoreCompatibilityError(
                    "Semantic embedding initialization and probe inference failed."
                )
            self.db = ChromaVectorDB(
                persist_directory=str(persist_directory),
                embedding_model=self.embedder.embedding_model,
                embedding_dimension=configured_dimension,
            )
            if (
                self.db.embedding_model != self.embedder.embedding_model
                or self.db.embedding_dimension != self.embedder.embedding_dimension
            ):
                raise EmbeddingStoreCompatibilityError(
                    "Configured ChromaDB collection identity does not match the "
                    "active semantic embedding model."
                )
            self.db.validate_migration_manifest()
        else:
            raise ValueError(
                "GEOGUARDIAN_VECTOR_STORE_PROVIDER must be 'local_json' or 'chromadb'."
            )
        self.graph = DisasterKnowledgeGraph()
        self.retriever = SOPRetriever(self.db, self.embedder)
        self.llm = LLMModelManager()
        self.grounded_context_builder = GroundedContextBuilder()
        self.grounded_answer_generator = GroundedAnswerGenerator(self.llm)
        self.cache = QueryCache()
        self.memory = ConversationMemoryManager()
        self.translator = NLLBTranslator()
        
        if preload_knowledge_base is True:
            self.preload_default_sops()

    def preload_default_sops(self):
        """
        Synchronizes verified documents from rag_knowledge_base when explicitly requested.
        Never injects mock documents or replaces an already populated database.
        """
        if self.db.documents:
            return
        if getattr(self.db, "storage_backend", "local_json") == "chromadb":
            raise RuntimeError(
                "The ChromaDB collection is empty; run the explicit JSON-to-Chroma "
                "migration before preloading document knowledge."
            )

        try:
            from scripts.sync_knowledge_base_to_vectordb import sync_vectordb

            sync_vectordb()
            self.db.load_local_db()
        except Exception as exc:
            raise RuntimeError(
                "Failed to synchronize the verified knowledge base into the vector database."
            ) from exc

        if not self.db.documents:
            raise RuntimeError(
                "Knowledge-base synchronization completed without loading any documents."
            )

    @staticmethod
    def _valid_graph_location(location: Any) -> Optional[str]:
        if not isinstance(location, str):
            return None
        location = location.strip()
        if (
            not location
            or len(location) > 100
            or not any(character.isalpha() for character in location)
            or any(unicodedata.category(character) == "Cc" for character in location)
            or not all(
                character.isalnum() or character.isspace() or character in " .,'-"
                for character in location
            )
        ):
            return None
        return location

    @classmethod
    def _query_graph_location(cls, query: str) -> Optional[str]:
        match = re.search(
            r"\b(?:in|near|at|around|location(?:\s+is)?|located\s+in)\s+"
            r"([\w][\w.'-]*(?:\s+[\w][\w.'-]*){0,2})",
            query,
            re.IGNORECASE,
        )
        if not match:
            return None

        ignored_terms = {
            "a", "an", "the", "this", "that", "my", "our", "affected", "incident",
            "area", "location", "city", "town", "village", "nearest", "nearby",
            "hospital", "hospitals", "shelter", "shelters", "please", "available",
            "is", "are", "was", "were", "has", "have", "can", "could", "should",
            "what", "which", "where", "there", "here", "flood", "fire", "earthquake",
        }
        words = match.group(1).split()
        location_words = []
        for word in words:
            if word.casefold() in ignored_terms:
                break
            if location_words and not (word.istitle() or word.isupper()):
                break
            location_words.append(word)
        if not location_words:
            return None
        return cls._valid_graph_location(" ".join(location_words))

    def process_query(self, 
                      query: str, 
                      session_id: str,
                      search_mode: str = "hybrid", 
                      filters: Optional[Dict[str, Any]] = None,
                      target_lang: str = "en",
                      model_choice: str = "Qwen 3.5 4B (Ollama)",
                      incident: Optional[Dict[str, Any]] = None,
                      knowledge_scope: Optional[str] = None) -> Dict[str, Any]:
        """
        Coordinates the entire query response lifecycle.
        """
        if knowledge_scope is not None and knowledge_scope not in (
            "general",
            "selected_document",
            "all_documents",
        ):
            raise ValueError(
                "knowledge_scope must be 'general', 'selected_document', or 'all_documents'."
            )
        document_id = filters.get("document_id") if isinstance(filters, dict) else None
        if knowledge_scope == "general" and document_id:
            raise ValueError("general scope cannot include a document_id filter.")
        effective_scope = knowledge_scope or (
            "selected_document"
            if isinstance(document_id, str) and document_id.strip()
            else "general"
        )
        if effective_scope == "selected_document" and (
            not isinstance(document_id, str) or not document_id.strip()
        ):
            raise ValueError("selected_document scope requires a document_id filter.")
        if effective_scope == "all_documents" and document_id:
            raise ValueError("all_documents scope cannot include a document_id filter.")
        cache_filters = dict(filters) if isinstance(filters, dict) else {}
        cache_filters["_knowledge_scope"] = effective_scope
        cache_filters["_chat_provider"] = self.llm.chat_provider
        if self.llm.chat_provider == "ollama":
            cache_filters["_ollama_model"] = self.llm.ollama_model
        if effective_scope != "general":
            cache_filters["_grounded_safety_version"] = "phase10_v1"

        start_time = time.time()
        latency = {}
        agent_logs = []
        
        # Configure model choice
        self.llm.set_model(model_choice)
        
        # Step 1: Guardrails Check
        guard_start = time.time()
        safety_status = SafetyGuardrails.check_query(query)
        latency["guardrails_ms"] = (time.time() - guard_start) * 1000
        
        agent_logs.append({
            "agent": "Safety Guardrail Agent",
            "action": "Input Inspection",
            "log": safety_status["details"],
            "status": "PASS" if safety_status["passed"] else "BLOCKED"
        })
        
        if not safety_status["passed"]:
            return {
                "response": f"Security Alert: {safety_status['reason']}. {safety_status['details']}",
                "generation_provider": "generation_skipped",
                "answer_method": None,
                "answer_citations": [],
                "answer_status": {
                    "retrieval_status": "retrieval_skipped",
                    "evidence_status": "not_applicable",
                    "generation_status": "generation_skipped",
                },
                "explainability": {"confidence": 0.0, "primary_source": "Blocked", "citations": []},
                "evaluation": {"groundedness_score": 0.0, "relevance_score": 0.0, "context_recall_score": 0.0},
                "latency_breakdown": latency,
                "agent_logs": agent_logs,
                "cache_hit": False
            }
            
        history = self.memory.get_history(session_id)

        # Cached answers do not include prior turns, so only reuse them for a
        # session with no conversation history.
        cache_start = time.time()
        cached_res = None
        if not history:
            cached_res = self.cache.get(
                query,
                search_mode,
                cache_filters,
                session_id=session_id,
                target_lang=target_lang,
                model_choice=model_choice,
            )
        latency["cache_lookup_ms"] = (time.time() - cache_start) * 1000
        
        if cached_res:
            cached_res["cache_hit"] = True
            cached_res["structured_reasoning"] = ReasoningEngine.process(
                query,
                retrieval_context=cached_res.get("retrieval_context"),
                llm_response=cached_res.get("response", ""),
                incident=incident
            )
            raw_response = cached_res.get("raw_response", cached_res.get("response", ""))
            self.memory.add_message(session_id, "user", query)
            self.memory.add_message(session_id, "assistant", raw_response)
            cached_res["response"], cached_res["translation_provider"] = (
                self.translator.translate_with_status(raw_response, target_lang)
            )
            return cached_res
            
        # Step 3: Run the configured local orchestration flow
        # A: Record request routing
        agent_logs.append({
            "agent": "Local Orchestrator",
            "action": "Request Routing",
            "log": "Running the configured retrieval, response, evaluation, and translation steps.",
            "status": "COMPLETED"
        })
        
        # B: Identify the separate document-analysis step as unavailable here.
        agent_logs.append({
            "agent": "Document Analyst",
            "action": "Independent Analysis",
            "log": "No separate document-analysis model is invoked for this chat request.",
            "status": "SKIPPED"
        })
        
        # C: Retrieval is opt-in for chat; no document scope means general conversation.
        ret_start = time.time()
        grounded_context = None
        full_document_text = None
        full_document_texts = None
        if effective_scope == "general":
            retrieval_res = {
                "context": "",
                "hits": [],
                "confidence": 0.0,
                "evidence": ExplainableAILogger.compile_evidence([]),
                "reranking": {"status": "skipped", "enabled": False},
            }
            retrieval_log = "Document retrieval skipped for general conversation."
            retrieval_status = "SKIPPED"
        else:
            try:
                retrieval_res = self.retriever.retrieve_context(
                    query,
                    search_mode=search_mode,
                    filters=filters,
                )
                retrieval_status = "SUCCESS"
                generation_hits = retrieval_res["hits"]
                if (
                    effective_scope == "selected_document"
                    and (
                        self.llm.requires_full_document_text(query)
                        or self.llm.requires_safety_evidence_extraction(query)
                    )
                    and isinstance(document_id, str)
                ):
                    generation_hits = self.retriever.get_document_hits(
                        document_id,
                        filters,
                    )
                    grounded_context = self.grounded_context_builder.build(
                        generation_hits
                    )
                    if grounded_context["omitted_for_budget"]:
                        full_document_text = ""
                    else:
                        full_document_text = (
                            self.retriever.get_document_text(document_id, filters)
                            or ""
                        )
                elif (
                    effective_scope == "all_documents"
                    and (
                        self.llm.requires_full_document_text(query)
                        or self.llm.requires_safety_evidence_extraction(query)
                    )
                ):
                    full_document_texts = {}
                    expanded_hits = []
                    processed_document_ids = set()
                    for hit in generation_hits:
                        metadata = hit.get("metadata")
                        if not isinstance(metadata, dict):
                            continue
                        retrieved_document_id = metadata.get("document_id")
                        if (
                            not isinstance(retrieved_document_id, str)
                            or not retrieved_document_id.strip()
                            or retrieved_document_id in processed_document_ids
                        ):
                            continue
                        processed_document_ids.add(retrieved_document_id)
                        document_hits = self.retriever.get_document_hits(
                            retrieved_document_id,
                            filters,
                        )
                        if not document_hits:
                            continue
                        expanded_hits.extend(document_hits)
                        document_text = self.retriever.get_document_text(
                            retrieved_document_id,
                            filters,
                        )
                        if isinstance(document_text, str) and document_text.strip():
                            full_document_texts[retrieved_document_id] = document_text

                    grounded_context = self.grounded_context_builder.build(
                        expanded_hits
                    )
                    if grounded_context["omitted_for_budget"]:
                        full_document_texts = {}
                else:
                    grounded_context = self.grounded_context_builder.build(
                        generation_hits
                    )
                retrieval_res["evidence_status"] = grounded_context["status"]
                retrieval_log = (
                    f"Searched the persistent "
                    f"{getattr(self.db, 'storage_backend', 'local_json')} vector index. "
                    f"Retrieved {len(retrieval_res['hits'])} matches; "
                    f"{len(grounded_context['passages'])} source-preserving passages "
                    "fit the grounded context budget."
                )
            except Exception:
                logger.exception("Document retrieval or evidence preparation failed.")
                retrieval_status = "UNAVAILABLE"
                retrieval_res = {
                    "context": "",
                    "hits": [],
                    "confidence": 0.0,
                    "evidence": ExplainableAILogger.compile_evidence([]),
                    "reranking": {"status": "not_applicable"},
                    "evidence_status": "retrieval_unavailable",
                }
                retrieval_log = (
                    "Document retrieval was unavailable; no document answer will be generated."
                )
        latency["retrieval_ms"] = (time.time() - ret_start) * 1000
        
        agent_logs.append({
            "agent": "Retriever Agent",
            "action": (
                f"Hybrid Search ({search_mode.upper()})"
                if effective_scope != "general"
                else "General Conversation"
            ),
            "log": retrieval_log,
            "status": retrieval_status,
        })
        
        # D: Graph Match only when a specific location is provided.
        incident_location = (
            incident.get("location") if isinstance(incident, dict) else None
        )
        graph_location = self._valid_graph_location(incident_location)
        if graph_location is None:
            graph_location = self._query_graph_location(query)

        graph_start = time.time()
        if graph_location is None:
            agent_logs.append({
                "agent": "Knowledge Graph Agent",
                "action": "Entity Pathfinding",
                "log": "Graph lookup skipped because no valid explicit location was provided.",
                "status": "SKIPPED"
            })
        else:
            try:
                graph_matches = self.graph.path_find_safe_hospital(graph_location)
                if graph_matches:
                    graph_log = (
                        f"Graph lookup returned {len(graph_matches)} result(s) "
                        f"for location {graph_location}."
                    )
                else:
                    graph_log = f"No graph matches found for location {graph_location}."
                agent_logs.append({
                    "agent": "Knowledge Graph Agent",
                    "action": "Entity Pathfinding",
                    "log": f"In-memory graph lookup: {graph_log}",
                    "status": "SUCCESS"
                })
            except Exception:
                agent_logs.append({
                    "agent": "Knowledge Graph Agent",
                    "action": "Entity Pathfinding",
                    "log": f"Graph lookup failed for location {graph_location}.",
                    "status": "FAILED"
                })
        latency["graph_lookup_ms"] = (time.time() - graph_start) * 1000
        
        # E: Generate a response and retain the actual provider.
        llm_start = time.time()
        if effective_scope == "general":
            raw_response, generation_provider = self.llm.generate_response_with_status(
                query,
                retrieval_res["context"],
                history,
                allow_context_fallback=False,
                allow_full_document_extraction=False,
                use_local_knowledge_assistant=False,
            )
            general_provider_status = {
                "ollama_local": "ollama_success",
                "gemini_api": "gemini_success",
                "local_knowledge_fallback": "local_knowledge_fallback",
                "provider_unavailable": "provider_unavailable",
                "generation_error": "generation_error",
            }.get(generation_provider, "provider_unavailable")
            answer_result = {
                "answer_method": {
                    "local_knowledge_fallback": "local_knowledge_fallback",
                    "gemini_api": "gemini_general_generation",
                    "ollama_local": "ollama_general_generation",
                    "provider_unavailable": "provider_unavailable",
                    "generation_error": "generation_error",
                }.get(generation_provider, "general_conversation"),
                "answer_citations": [],
                "evidence_status": "not_applicable",
                "generation_status": (
                    "generation_unavailable"
                    if generation_provider == "provider_unavailable"
                    else "generation_error"
                    if generation_provider == "generation_error"
                    else "generation_successful"
                ),
                "provider_status": general_provider_status,
            }
        elif retrieval_status != "SUCCESS":
            raw_response = (
                "Retrieval unavailable: document search failed, so no document "
                "answer was generated."
            )
            generation_provider = "generation_skipped"
            answer_result = {
                "answer_method": None,
                "answer_citations": [],
                "evidence_status": "retrieval_unavailable",
                "generation_status": "generation_skipped",
            }
        else:
            if grounded_context is None:
                raise RuntimeError(
                    "Grounded evidence context was not prepared for successful retrieval."
                )
            if full_document_texts is not None:
                answer_result = self.grounded_answer_generator.generate(
                    query,
                    grounded_context,
                    history,
                    full_document_texts=full_document_texts,
                )
            else:
                answer_result = self.grounded_answer_generator.generate(
                    query,
                    grounded_context,
                    history,
                    full_document_text=full_document_text,
                )
            raw_response = answer_result["response"]
            generation_provider = answer_result["generation_provider"]
            retrieval_res["evidence_status"] = answer_result["evidence_status"]
        latency["llm_generation_ms"] = (time.time() - llm_start) * 1000
        generation_status = (
            "UNAVAILABLE"
            if answer_result["generation_status"] == "generation_unavailable"
            else "SKIPPED"
            if answer_result["generation_status"] == "generation_skipped"
            else "FAILED"
            if answer_result["generation_status"] == "generation_error"
            else "FALLBACK"
            if generation_provider == "rule_based_extractive"
            else "SUCCESS"
        )
        
        agent_logs.append({
            "agent": "Response Generator",
            "action": generation_provider,
            "log": (
                "No generation was attempted because document evidence was insufficient."
                if answer_result["generation_status"] == "generation_skipped"
                else "The selected general-chat provider did not respond."
                if generation_provider == "provider_unavailable"
                else "The selected general-chat provider returned an unusable answer."
                if generation_provider == "generation_error"
                else "No configured grounded generation provider produced a verifiable answer."
                if generation_provider == "generation_unavailable"
                else "Extracted exact supporting text and attached source citations."
                if generation_provider == "rule_based_extractive"
                else (
                    f"Generated a response using {generation_provider} and "
                    f"{len(retrieval_res['hits'])} retrieved chunks."
                )
            ),
            "status": generation_status,
        })
        
        # F: Calculate heuristic text metrics; this is not fact verification.
        eval_start = time.time()
        eval_metrics = RAGEvaluator.evaluate(query, retrieval_res["context"], raw_response, latency["llm_generation_ms"])
        latency["evaluation_ms"] = (time.time() - eval_start) * 1000
        
        agent_logs.append({
            "agent": "Heuristic Response Evaluator",
            "action": "Text Similarity Metrics",
            "log": (
                f"Calculated heuristic scores: groundedness="
                f"{eval_metrics['groundedness_score']}%, relevance="
                f"{eval_metrics['relevance_score']}%, recall="
                f"{eval_metrics['context_recall_score']}%. These are not "
                "independent fact verification or accuracy measurements."
            ),
            "status": "SUCCESS"
        })
        
        # Translate response if requested
        trans_start = time.time()
        translated_response, translation_provider = (
            self.translator.translate_with_status(raw_response, target_lang)
        )
        latency["translation_ms"] = (time.time() - trans_start) * 1000
        
        agent_logs.append({
            "agent": "Translation",
            "action": translation_provider,
            "log": (
                "Used a local phrase-substitution dictionary; this is not NLLB "
                "machine translation."
                if translation_provider == "dictionary_substitution_fallback"
                else "No machine translation was performed."
            ),
            "status": (
                "FALLBACK"
                if translation_provider == "dictionary_substitution_fallback"
                else "SKIPPED"
            )
        })
        
        # Save user dialogue turn to Memory
        self.memory.add_message(session_id, "user", query)
        self.memory.add_message(session_id, "assistant", raw_response)
        
        total_time_ms = (time.time() - start_time) * 1000
        latency["total_latency_ms"] = total_time_ms
        
        # Get structured reasoning payload
        reasoning_payload = ReasoningEngine.process(query, retrieval_context=retrieval_res, llm_response=raw_response, incident=incident)
        
        output_res = {
            "response": translated_response,
            "raw_response": raw_response,
            "generation_provider": generation_provider,
            "answer_method": answer_result.get("answer_method"),
            "answer_citations": answer_result.get("answer_citations", []),
            "answer_status": {
                "retrieval_status": (
                    "retrieval_skipped"
                    if effective_scope == "general"
                    else "retrieval_unavailable"
                    if retrieval_status != "SUCCESS"
                    else "retrieval_successful"
                ),
                "evidence_status": answer_result["evidence_status"],
                "generation_status": answer_result["generation_status"],
                "provider_status": answer_result.get(
                    "provider_status",
                    "skipped"
                    if answer_result["generation_status"] == "generation_skipped"
                    else "unavailable"
                    if answer_result["generation_status"] == "generation_unavailable"
                    else "used",
                ),
                "fallback_reason": answer_result.get("fallback_reason"),
            },
            "translation_provider": translation_provider,
            "structured_reasoning": reasoning_payload,
            "retrieval_context": retrieval_res,
            "explainability": {
                "confidence": retrieval_res.get("confidence", 0.0),
                "evidence": retrieval_res.get(
                    "evidence",
                    ExplainableAILogger.compile_evidence([]),
                ),
                "answer_citations": answer_result.get("answer_citations", []),
            },
            "evaluation": eval_metrics,
            "latency_breakdown": latency,
            "agent_logs": agent_logs,
            "cache_hit": False
        }
        
        # Store in cache
        if answer_result["generation_status"] not in {
            "generation_unavailable",
            "generation_error",
        }:
            self.cache.set(
                query,
                search_mode,
                output_res,
                filters=cache_filters,
                session_id=session_id,
                target_lang=target_lang,
                model_choice=model_choice,
            )
        
        return output_res
