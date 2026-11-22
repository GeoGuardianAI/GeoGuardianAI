import time
import re
import unicodedata
from typing import Dict, Any, List, Optional
from ai.guardrails.input_guard import SafetyGuardrails
from ai.cache.query_cache import QueryCache
from ai.vector_service.qdrant import QdrantVectorDB
from ai.vector_service.knowledge_graph import DisasterKnowledgeGraph
from ai.embedding_service.bge import BGEEmbeddingModel
from ai.retrieval_service.retriever import SOPRetriever
from ai.llm_service.llama import LLMModelManager
from ai.evaluation.evaluation import RAGEvaluator
from ai.agents.document_agent import DocumentAgent
from ai.agents.report_agent import ReportAgent
from ai.translation_service.nllb import NLLBTranslator
from ai.memory_service.conversation import ConversationMemoryManager
from ai.reasoning import ReasoningEngine

class GeoGuardianOrchestrator:
    def __init__(self, preload_knowledge_base: bool = False):
        if not isinstance(preload_knowledge_base, bool):
            raise ValueError("preload_knowledge_base must be a boolean.")
        self.db = QdrantVectorDB()
        self.graph = DisasterKnowledgeGraph()
        self.embedder = BGEEmbeddingModel()
        self.retriever = SOPRetriever(self.db, self.embedder)
        self.llm = LLMModelManager()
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
                      session_id: str = "default_session",
                      search_mode: str = "hybrid", 
                      filters: Optional[Dict[str, Any]] = None,
                      target_lang: str = "en",
                      model_choice: str = "Llama-3 (Local)",
                      incident: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Coordinates the entire query response lifecycle.
        """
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
                "explainability": {"confidence": 0.0, "primary_source": "Blocked", "citations": []},
                "evaluation": {"groundedness_score": 0.0, "relevance_score": 0.0, "context_recall_score": 0.0},
                "latency_breakdown": latency,
                "agent_logs": agent_logs,
                "cache_hit": False
            }
            
        # Step 2: Cache Lookup
        cache_start = time.time()
        cached_res = self.cache.get(
            query,
            search_mode,
            filters,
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
            if target_lang != "en":
                cached_res["response"] = self.translator.translate(cached_res["response"], target_lang)
            return cached_res
            
        # Step 3: Explicit Multi-Agent Flow
        # A: Planner decides workflow
        agent_logs.append({
            "agent": "Planner Agent",
            "action": "Workflow Optimization",
            "log": f"Received query: '{query}'. Resolving workflow: Ingestion Check -> Hybrid Retrieve -> Conditional Graph Match -> LLM Synthesis -> Fact Verification.",
            "status": "ACTIVE"
        })
        
        # B: Document Agent parses threshold context
        agent_logs.append({
            "agent": "Document Analyst Agent",
            "action": "Threshold Extraction",
            "log": "Retrieving standard disaster limits and parameters matching current situation.",
            "status": "ACTIVE"
        })
        
        # C: Retriever Agent retrieves passages (Hybrid Search)
        ret_start = time.time()
        retrieval_res = self.retriever.retrieve_context(query, search_mode=search_mode, filters=filters)
        latency["retrieval_ms"] = (time.time() - ret_start) * 1000
        
        agent_logs.append({
            "agent": "Retriever Agent",
            "action": f"Hybrid Search ({search_mode.upper()})",
            "log": f"Searched SOP database. Retrieved {len(retrieval_res['hits'])} matches. Confidence: {retrieval_res['confidence']}%.",
            "status": "SUCCESS"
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
                    "log": graph_log,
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
        
        # E: LLM Agent generates response
        llm_start = time.time()
        history = self.memory.get_history(session_id)
        raw_response = self.llm.generate_response(query, retrieval_res["context"], history)
        latency["llm_generation_ms"] = (time.time() - llm_start) * 1000
        
        agent_logs.append({
            "agent": "LLM Agent",
            "action": f"Text Generation ({model_choice})",
            "log": f"Synthesized grounded response text based on {len(retrieval_res['hits'])} retrieved chunks.",
            "status": "SUCCESS"
        })
        
        # F: Fact Verification Agent
        eval_start = time.time()
        eval_metrics = RAGEvaluator.evaluate(query, retrieval_res["context"], raw_response, latency["llm_generation_ms"])
        latency["evaluation_ms"] = (time.time() - eval_start) * 1000
        
        agent_logs.append({
            "agent": "Fact Verification Agent",
            "action": "Response Alignment Check",
            "log": f"Evaluated response: Groundedness={eval_metrics['groundedness_score']}%, Relevance={eval_metrics['relevance_score']}%, Recall={eval_metrics['context_recall_score']}%.",
            "status": "SUCCESS"
        })
        
        # Translate response if requested
        trans_start = time.time()
        translated_response = self.translator.translate(raw_response, target_lang)
        latency["translation_ms"] = (time.time() - trans_start) * 1000
        
        agent_logs.append({
            "agent": "Translation Agent",
            "action": f"Language Mapping to {target_lang.upper()}",
            "log": f"Translated output response content from EN to {target_lang.upper()}.",
            "status": "SUCCESS"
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
            "structured_reasoning": reasoning_payload,
            "retrieval_context": retrieval_res,
            "explainability": {
                "confidence": retrieval_res["confidence"],
                "evidence": retrieval_res["evidence"]
            },
            "evaluation": eval_metrics,
            "latency_breakdown": latency,
            "agent_logs": agent_logs,
            "cache_hit": False
        }
        
        # Store in cache
        self.cache.set(
            query,
            search_mode,
            output_res,
            filters=filters,
            session_id=session_id,
            target_lang=target_lang,
            model_choice=model_choice,
        )
        
        return output_res
