import os
import re
import json
import logging
import random
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Any, List, Optional

import httpx
from google import genai
from google.genai import errors as genai_errors

from ai.llm_service.local_knowledge import LocalKnowledgeAssistant

logger = logging.getLogger(__name__)
_ollama_diagnostics_logger = logging.getLogger("uvicorn.error")

_DEFAULT_GEMINI_MAX_OUTPUT_TOKENS = 4096
_MAX_GEMINI_OUTPUT_TOKENS = 65536
_DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
_DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"
_DEFAULT_OLLAMA_TIMEOUT_SECONDS = 120
_DEFAULT_OLLAMA_NUM_CTX = 4096
_DEFAULT_OLLAMA_NUM_PREDICT = 1024
_OLLAMA_MAX_HISTORY_MESSAGES = 12
_OLLAMA_MAX_HISTORY_CHARS = 6000
_LOCAL_KNOWLEDGE_PROVIDER = "local_knowledge_fallback"
_GEMINI_DIAGNOSTIC_LIMIT = 500
_GEMINI_MAX_ATTEMPTS = 3
_GEMINI_RETRY_BASE_DELAY_SECONDS = 0.5
_GEMINI_MAX_RETRY_DELAY_SECONDS = 2.0
_GEMINI_RETRYABLE_STATUS_CODES = frozenset({408, 429})


class GeminiResponseError(ValueError):
    pass


class OllamaUnavailableError(RuntimeError):
    pass


class OllamaGenerationError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        diagnostic_code: str = "generation_error",
        http_status: Optional[int] = None,
    ):
        super().__init__(message)
        self.diagnostic_code = diagnostic_code
        self.http_status = http_status


def _log_ollama_response_metadata(result: Dict[str, Any]) -> None:
    done_value = result.get("done")
    done = done_value if type(done_value) is bool else None

    done_reason_value = result.get("done_reason")
    if isinstance(done_reason_value, str):
        done_reason = (
            done_reason_value
            if done_reason_value in {"stop", "length", "tool_calls"}
            else "other"
        )
    else:
        done_reason = None

    def safe_count(value: Any) -> Optional[int]:
        return value if type(value) is int and value >= 0 else None

    _ollama_diagnostics_logger.info(
        "Ollama response metadata: done=%s done_reason=%s "
        "prompt_eval_count=%s eval_count=%s",
        done,
        done_reason,
        safe_count(result.get("prompt_eval_count")),
        safe_count(result.get("eval_count")),
    )


def _configured_chat_provider() -> str:
    provider = os.getenv("GEOGUARDIAN_CHAT_PROVIDER", "ollama").strip().casefold()
    if provider not in {"ollama", "gemini", "local"}:
        raise RuntimeError(
            "GEOGUARDIAN_CHAT_PROVIDER must be 'ollama', 'gemini', or 'local'."
        )
    return provider


def _configured_ollama_base_url() -> str:
    value = os.getenv("OLLAMA_BASE_URL", _DEFAULT_OLLAMA_BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError(
            "OLLAMA_BASE_URL must be an HTTP(S) URL without credentials, "
            "query parameters, or a fragment."
        )
    return value


def _configured_positive_int(
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _sanitize_gemini_diagnostic(
    value: str,
    api_key: Optional[str],
    prompt: Optional[str] = None,
) -> str:
    diagnostic = str(value)
    if api_key:
        diagnostic = diagnostic.replace(api_key, "[REDACTED]")
    if prompt:
        diagnostic = diagnostic.replace(prompt, "[REDACTED]")
        user_prompt = prompt.rsplit("\nUser: ", 1)[-1].split(
            "\nAssistant:", 1
        )[0]
        if user_prompt:
            diagnostic = diagnostic.replace(user_prompt, "[REDACTED]")
    diagnostic = re.sub(
        r"(?i)[\"']?\bauthorization[\"']?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+(?:\s+[^\s,;}]+)?)",
        "authorization=[REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+",
        r"\1 [REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"(?i)([\"']?(?:x[-_]?goog[-_]?api[-_]?key|x[-_]?api[-_]?key|api[\s_-]?key|key|access[_-]?token|refresh[_-]?token|id[_-]?token)[\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|(?:bearer\s+)?[^\s,;}]+)",
        r"\1[REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(
        r"(?i)([?&](?:key|api_key|access_token|token)=)[^&\s]+",
        r"\1[REDACTED]",
        diagnostic,
    )
    diagnostic = re.sub(r"(?i)https?://[^\s\"'<>]+", "[REDACTED_URL]", diagnostic)
    diagnostic = diagnostic.replace("\r", " ").replace("\n", " ")
    return diagnostic[:_GEMINI_DIAGNOSTIC_LIMIT]


def _gemini_http_status_code(error: Exception) -> Optional[int]:
    candidates = (
        getattr(error, "code", None),
        getattr(error, "status_code", None),
        getattr(getattr(error, "response", None), "status_code", None),
    )
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.isdecimal():
            candidate = int(candidate)
        if (
            isinstance(candidate, int)
            and not isinstance(candidate, bool)
            and 100 <= candidate <= 599
        ):
            return candidate
    return None


def _configured_gemini_max_output_tokens() -> int:
    value = os.getenv("GEMINI_MAX_OUTPUT_TOKENS")
    if value is None:
        return _DEFAULT_GEMINI_MAX_OUTPUT_TOKENS
    try:
        token_limit = int(value)
    except ValueError:
        logger.warning(
            "Invalid GEMINI_MAX_OUTPUT_TOKENS; using the default of %s.",
            _DEFAULT_GEMINI_MAX_OUTPUT_TOKENS,
        )
        return _DEFAULT_GEMINI_MAX_OUTPUT_TOKENS
    if not 1 <= token_limit <= _MAX_GEMINI_OUTPUT_TOKENS:
        logger.warning(
            "GEMINI_MAX_OUTPUT_TOKENS must be between 1 and %s; using the default.",
            _MAX_GEMINI_OUTPUT_TOKENS,
        )
        return _DEFAULT_GEMINI_MAX_OUTPUT_TOKENS
    return token_limit


# Query words that carry no subject meaning -- never used to judge whether the
# retrieved SOP context addresses the question.
_GENERIC_QUERY_WORDS = frozenset({
    "a", "about", "above", "after", "again", "against", "all", "also", "am", "an", "and",
    "any", "are", "as", "at", "be", "because", "been", "before", "being", "below", "between",
    "both", "but", "by", "can", "could", "did", "do", "does", "doing", "down", "during",
    "each", "enough", "etc", "few", "for", "from", "further", "had", "has", "have", "having",
    "he", "her", "here", "hers", "herself", "him", "himself", "his", "how", "i", "if", "in",
    "into", "is", "it", "its", "itself", "just", "let", "like", "may", "me", "might", "more",
    "most", "much", "my", "myself", "neither", "no", "nor", "not", "now", "of", "off", "on",
    "once", "only", "or", "other", "others", "our", "ours", "ourselves", "out", "over", "own",
    "please", "perhaps", "really", "same", "shall", "she", "should", "since", "so", "some",
    "such", "than", "that", "the", "their", "theirs", "them", "themselves", "then", "there",
    "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "us",
    "very", "was", "we", "were", "what", "when", "where", "which", "while", "who", "whom",
    "why", "will", "with", "would", "yet", "you", "your", "yours", "yourself", "yourselves",
    "must", "give", "show", "tell", "explain", "describe", "find", "want", "needs", "need",
    # Conversational & instruction meta-words
    "summarize", "summary", "main", "uploaded", "document", "documents", "guidelines", "guideline",
    "say", "says", "said", "cite", "citing", "relevant", "section", "sections", "clause",
    "considering", "consider", "displayed", "distinguish", "next", "doing", "recommendations",
    "recommendation", "recommended", "according", "official", "evidence", "answers", "answer"
})

class LLMModelManager:
    def __init__(self):
        self.model_name = "Qwen 3.5 4B (Ollama)"
        self.gemini_key = os.getenv("GEMINI_API_KEY")
        self.gemini_max_output_tokens = _configured_gemini_max_output_tokens()
        self.chat_provider = _configured_chat_provider()
        self.ollama_base_url = _configured_ollama_base_url()
        self.ollama_model = os.getenv(
            "OLLAMA_MODEL",
            _DEFAULT_OLLAMA_MODEL,
        ).strip()
        if not self.ollama_model:
            raise RuntimeError("OLLAMA_MODEL must not be empty.")
        self.ollama_timeout_seconds = _configured_positive_int(
            "OLLAMA_TIMEOUT_SECONDS",
            _DEFAULT_OLLAMA_TIMEOUT_SECONDS,
            1,
            600,
        )
        self.ollama_num_ctx = _configured_positive_int(
            "OLLAMA_NUM_CTX",
            _DEFAULT_OLLAMA_NUM_CTX,
            1024,
            8192,
        )
        self.ollama_num_predict = _configured_positive_int(
            "OLLAMA_NUM_PREDICT",
            _DEFAULT_OLLAMA_NUM_PREDICT,
            1,
            2048,
        )
        self.local_knowledge_assistant = LocalKnowledgeAssistant()
        
    def set_model(self, model_name: str):
        self.model_name = model_name

    def call_ollama(
        self,
        prompt: str | List[Dict[str, str]],
    ) -> str:
        if isinstance(prompt, str):
            messages = [{"role": "user", "content": prompt}]
        elif isinstance(prompt, list) and prompt and all(
            isinstance(message, dict)
            and message.get("role") in {"system", "user", "assistant"}
            and isinstance(message.get("content"), str)
            for message in prompt
        ):
            messages = prompt
        else:
            raise TypeError("Ollama input must be a prompt or chat message list.")

        url = f"{self.ollama_base_url}/api/chat"
        data = {
            "model": self.ollama_model,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {
                "num_ctx": self.ollama_num_ctx,
                "num_predict": self.ollama_num_predict,
                "temperature": 0.7,
            },
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(data).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                req,
                timeout=self.ollama_timeout_seconds,
            ) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404 or 500 <= exc.code <= 599:
                raise OllamaUnavailableError(
                    "Ollama is unavailable or the configured model is missing."
                ) from exc
            raise OllamaGenerationError(
                "Ollama rejected the generation request.",
                diagnostic_code="http_rejected",
                http_status=exc.code,
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise OllamaUnavailableError("Ollama could not be reached in time.") from exc

        try:
            result = json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise OllamaGenerationError(
                "Ollama returned an invalid response.",
                diagnostic_code="invalid_json",
            ) from exc
        if not isinstance(result, dict):
            raise OllamaGenerationError(
                "Ollama returned a malformed response.",
                diagnostic_code="malformed_response",
            )
        _log_ollama_response_metadata(result)
        if result.get("done") is False:
            raise OllamaGenerationError(
                "Ollama returned an incomplete response.",
                diagnostic_code="incomplete_response",
            )
        if result.get("error"):
            raise OllamaGenerationError(
                "Ollama reported an inference error.",
                diagnostic_code="inference_error",
            )

        message = result.get("message")
        if not isinstance(message, dict):
            raise OllamaGenerationError(
                "Ollama returned no assistant message.",
                diagnostic_code="missing_assistant_message",
            )
        message_role = message.get("role")
        if message_role is not None and message_role != "assistant":
            raise OllamaGenerationError(
                "Ollama returned an unexpected message role.",
                diagnostic_code="unexpected_message_role",
            )
        content = message.get("content")
        if not isinstance(content, str):
            raise OllamaGenerationError(
                "Ollama returned no final answer text.",
                diagnostic_code="missing_final_answer",
            )
        answer = self._extract_final_answer(content)
        if not answer:
            raise OllamaGenerationError(
                "Ollama returned an empty final answer.",
                diagnostic_code="empty_final_answer",
            )
        return answer

    @staticmethod
    def _extract_final_answer(content: str) -> str:
        # Ollama may return thinking in a separate message field; only content is
        # considered here. Also remove explicit think blocks if a model embeds them.
        answer = re.sub(
            r"<think\b[^>]*>.*?</think\s*>",
            "",
            content,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if re.search(r"</?think\b", answer, re.IGNORECASE):
            raise OllamaGenerationError(
                "Ollama returned an incomplete thinking block.",
                diagnostic_code="incomplete_thinking_block",
            )
        return answer.strip()

    @staticmethod
    def _bounded_history_messages(
        history: Optional[List[Dict[str, str]]],
    ) -> List[Dict[str, str]]:
        bounded = []
        remaining_chars = _OLLAMA_MAX_HISTORY_CHARS
        for message in reversed((history or [])[-_OLLAMA_MAX_HISTORY_MESSAGES:]):
            if remaining_chars <= 0:
                break
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content")
            if role not in {"user", "assistant"} or not isinstance(content, str):
                continue
            content = content[-min(1200, remaining_chars):]
            if not content:
                continue
            bounded.append({"role": role, "content": content})
            remaining_chars -= len(content)
            if remaining_chars <= 0:
                break
        bounded.reverse()
        return bounded

    def _local_knowledge_fallback(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]],
        unavailable_message: str,
    ) -> tuple[str, str]:
        response = self.local_knowledge_assistant.answer(query, history)
        if response.startswith("I do not have enough information in the local knowledge base"):
            return unavailable_message, "provider_unavailable"
        return response, _LOCAL_KNOWLEDGE_PROVIDER

    def _generate_general_response(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]],
        system_instruction: str,
    ) -> tuple[str, str]:
        if self.chat_provider == "local":
            return (
                self.local_knowledge_assistant.answer(query, history),
                _LOCAL_KNOWLEDGE_PROVIDER,
            )

        if self.chat_provider == "gemini":
            if not self.gemini_key:
                return self._local_knowledge_fallback(
                    query,
                    history,
                    "Provider unavailable: Gemini was selected but no API key is configured.",
                )
            history_text = "\n".join(
                f"{message['role'].capitalize()}: {message['content']}"
                for message in self._bounded_history_messages(history)
            )
            try:
                return self.call_gemini(
                    f"System: {system_instruction}\n\n"
                    f"Conversation History:\n{history_text}\n\n"
                    f"User: {query}\nAssistant:"
                ), "gemini_api"
            except Exception as error:
                logger.warning(
                    "Configured Gemini provider failed (%s).",
                    type(error).__name__,
                )
                return self._local_knowledge_fallback(
                    query,
                    history,
                    "Provider unavailable: the configured Gemini provider did not respond.",
                )

        messages = [{"role": "system", "content": system_instruction}]
        messages.extend(self._bounded_history_messages(history))
        messages.append({"role": "user", "content": query})
        try:
            return self.call_ollama(messages), "ollama_local"
        except OllamaUnavailableError as error:
            logger.warning(
                "Configured Ollama provider is unavailable (%s).",
                type(error).__name__,
            )
            return self._local_knowledge_fallback(
                query,
                history,
                "Provider unavailable: the configured local Ollama model could not respond.",
            )
        except OllamaGenerationError as error:
            logger.warning(
                "Configured Ollama generation failed "
                "(type=%s, reason=%s, http_status=%s).",
                type(error).__name__,
                error.diagnostic_code,
                error.http_status,
            )
            return (
                "Generation error: the configured local model did not return a usable "
                "answer. Please retry.",
                "generation_error",
            )

    def call_gemini(self, prompt: str) -> str:
        for attempt in range(_GEMINI_MAX_ATTEMPTS):
            try:
                with genai.Client(api_key=os.getenv("GEMINI_API_KEY")) as client:
                    interaction = client.interactions.create(
                        model="models/gemini-3.8-flash",
                        input=prompt,
                        generation_config={
                            "max_output_tokens": self.gemini_max_output_tokens,
                            "thinking_level": "medium",
                        },
                        store=False,
                    )
                response_text = getattr(interaction, "output_text", None)
                if not isinstance(response_text, str) or not response_text.strip():
                    raise GeminiResponseError(
                        "response contains no final generated text"
                    )
                return response_text
            except genai_errors.APIError as error:
                status_code = getattr(error, "code", None)
                retryable = (
                    status_code in _GEMINI_RETRYABLE_STATUS_CODES
                    or isinstance(status_code, int) and 500 <= status_code <= 599
                )
                if not retryable or attempt + 1 == _GEMINI_MAX_ATTEMPTS:
                    self._log_gemini_failure(error, attempt + 1, prompt)
                    raise
            except httpx.RequestError as error:
                if attempt + 1 == _GEMINI_MAX_ATTEMPTS:
                    self._log_gemini_failure(error, attempt + 1, prompt)
                    raise
            except Exception as error:
                self._log_gemini_failure(error, attempt + 1, prompt)
                raise

            delay_limit = min(
                _GEMINI_RETRY_BASE_DELAY_SECONDS * (2**attempt),
                _GEMINI_MAX_RETRY_DELAY_SECONDS,
            )
            time.sleep(random.uniform(0.0, delay_limit))

    def _log_gemini_failure(
        self,
        error: Exception,
        attempt: int,
        prompt: str,
    ) -> None:
        status_code = _gemini_http_status_code(error)
        provider_message = getattr(error, "message", None)
        if isinstance(error, GeminiResponseError):
            provider_message = str(error)
        detail = (
            _sanitize_gemini_diagnostic(
                provider_message,
                self.gemini_key,
                prompt,
            )
            if isinstance(provider_message, str)
            else "<empty>"
        )
        if isinstance(error, genai_errors.APIError) or status_code is not None:
            logger.warning(
                "Gemini API request failed (attempt=%s/%s, status=%s, detail=%s); "
                "using the configured local fallback path.",
                attempt,
                _GEMINI_MAX_ATTEMPTS,
                status_code if status_code is not None else "unknown",
                detail,
            )
        elif isinstance(error, httpx.RequestError):
            logger.warning(
                "Gemini network request failed "
                "(%s, attempt=%s/%s, status=%s, detail=%s); "
                "using the configured local fallback path.",
                type(error).__name__,
                attempt,
                _GEMINI_MAX_ATTEMPTS,
                status_code if status_code is not None else "unknown",
                detail,
            )
        elif isinstance(error, GeminiResponseError):
            logger.warning(
                "Gemini response structure was unexpected "
                "(attempt=%s/%s, detail=%s); "
                "using the configured local fallback path.",
                attempt,
                _GEMINI_MAX_ATTEMPTS,
                detail,
            )
        else:
            logger.warning(
                "Gemini request failed with an unexpected error "
                "(%s, attempt=%s/%s, status=%s, detail=%s); "
                "using the configured local fallback path.",
                type(error).__name__,
                attempt,
                _GEMINI_MAX_ATTEMPTS,
                status_code if status_code is not None else "unknown",
                detail,
            )

    def generate_response(self, query: str, context: str, history: List[Dict[str, str]] = None) -> str:
        response, _provider = self.generate_response_with_status(query, context, history)
        return response

    def generate_response_with_status(
        self,
        query: str,
        context: str,
        history: List[Dict[str, str]] = None,
        selected_document_text: Optional[str] = None,
        allow_context_fallback: bool = True,
        allow_full_document_extraction: bool = True,
        use_local_knowledge_assistant: bool = True,
    ) -> tuple[str, str]:
        """
        Generate a response and report the provider that actually produced it.
        """
        # Format the system prompt with context and history
        history_str = ""
        if history:
            for msg in history:
                role = "User" if msg["role"] == "user" else "Assistant"
                history_str += f"{role}: {msg['content']}\n"

        if allow_context_fallback:
            system_instruction = (
                "You are GeoGuardian AI, a disaster management and response assistant. "
                "Answer document questions strictly using the provided indexed context. "
                "If the context does not contain the answer, say "
                "\"According to official SOPs, this information is not registered.\" "
                "Answer document questions directly and preserve requested lists without "
                "omission. Only include a priority recommendation when the user explicitly "
                "requests one; use a supported priority or state that evidence is insufficient."
            )
        else:
            system_instruction = (
                "You are Tactical Copilot, a general-purpose conversational assistant that "
                "also supports disaster-management topics. You can help with academic, "
                "technical, creative, and casual questions. Prioritize the latest user request. "
                "Use earlier messages to maintain topic and project continuity, but do not "
                "repeat previous explanations unless asked. Answer every part of the latest "
                "request in the order asked. Match the explanation depth to the question; use "
                "clear headings, numbered steps, and tables when useful. Handle follow-ups "
                "directly and build on the existing conversation rather than restarting. No "
                "uploaded documents are being searched. Do not invent real-time conditions, "
                "local resource availability, or incident facts that were not provided; state "
                "when current or incident-specific information is unavailable. Do not claim "
                "to have performed searches, executions, or real-world actions that you have "
                "not performed. Provide only the final answer; do not reveal private reasoning "
                "or thinking traces. You are advisory only: do not create missions, dispatch "
                "teams, allocate resources, or bypass operator approval."
            )

        prompt = f"""
System: {system_instruction}

Indexed context:
{context}

Conversation History:
{history_str}

User: {query}
Assistant:
"""

        if allow_full_document_extraction and self.requires_full_document_text(query):
            if not selected_document_text:
                return (
                    "Insufficient evidence: select an indexed document to extract "
                    "a complete document-scoped answer.",
                    "rule_based_extractive",
                )
            return (
                self._answer_from_context(query, selected_document_text),
                "rule_based_extractive",
            )

        if not allow_context_fallback:
            return self._generate_general_response(
                query,
                history,
                system_instruction,
            )

        if self.chat_provider == "gemini" and self.gemini_key:
            try:
                return self.call_gemini(prompt), "gemini_api"
            except Exception as error:
                logger.warning(
                    "Configured Gemini provider failed (%s).",
                    type(error).__name__,
                )

        if self.chat_provider == "ollama":
            try:
                return self.call_ollama(prompt), "ollama_local"
            except OllamaUnavailableError as error:
                logger.warning(
                    "Configured Ollama provider is unavailable (%s).",
                    type(error).__name__,
                )
            except OllamaGenerationError as error:
                logger.warning(
                    "Configured Ollama generation failed "
                    "(type=%s, reason=%s, http_status=%s).",
                    type(error).__name__,
                    error.diagnostic_code,
                    error.http_status,
                )
                return (
                    "Generation error: the configured local model did not return a "
                    "usable answer. Please retry.",
                    "generation_error",
                )

        if use_local_knowledge_assistant:
            return self._local_knowledge_fallback(
                query,
                history,
                "Provider unavailable: the selected generation provider did not respond.",
            )

        if allow_context_fallback:
            logger.warning("Configured provider did not respond; using context extraction.")
            return self.fallback_synthesizer(query, context), "rule_based_context_fallback"
        return (
            "Provider unavailable: the configured generation provider did not respond.",
            "provider_unavailable",
        )

    def _query_addressed_by_context(self, query: str, context: str) -> bool:
        """
        Conservative grounding gate for the rule-based synthesizer.

        Compares whole Unicode tokens while excluding generic query language.
        """
        tokens = self._text_tokens(query)
        content = [
            t for t in tokens
            if len(t) >= 2
            and t not in _GENERIC_QUERY_WORDS
            and not t.replace(".", "").isdigit()
        ]
        if not content:
            return False

        context_tokens = set(self._text_tokens(context))
        present_tokens = [
            token for token in content
            if self._token_matches_context(token, context_tokens)
        ]
        if not present_tokens:
            return False

        ratio = len(present_tokens) / len(content)
        return ratio >= 0.40 or len(present_tokens) >= 3

    @staticmethod
    def _text_tokens(text: str) -> List[str]:
        tokens = []
        current = []
        for character in unicodedata.normalize("NFC", text).casefold():
            if character.isalnum() or unicodedata.category(character).startswith("M"):
                current.append(character)
            elif current:
                tokens.append("".join(current))
                current = []
        if current:
            tokens.append("".join(current))
        return tokens

    @staticmethod
    def _token_matches_context(token: str, context_tokens: set[str]) -> bool:
        if token in context_tokens:
            return True
        for suffix in ("ing", "ed", "es", "s", "d"):
            if token.endswith(suffix):
                root = token[:-len(suffix)]
                if len(root) >= 4 and root in context_tokens:
                    return True
        return False

    @staticmethod
    def _requested_heading(query: str) -> Optional[str]:
        match = re.search(
            r"\bunder\s+(?:(?:the\s+)?(?:heading|section)"
            r"(?:\s*[:=-]\s*|\s+))?(.+?)"
            r"(?=\s+\b(?:in|from|of)\s+(?:the|this|my|selected|uploaded|document)\b"
            r"|\s+\b(?:return|show|provide|list|extract|enumerate|use)\b"
            r"|[:?.!,;]|$)",
            query,
            re.IGNORECASE,
        )
        return match.group(1).strip(" `\"'") if match else None

    @staticmethod
    def _requested_high_priority_list_heading(query: str) -> Optional[str]:
        if not re.search(r"\bhigh[\s-]+priority\b", query, re.IGNORECASE):
            return None
        if not re.search(r"\b(?:items?|points?|situations?)\b", query, re.IGNORECASE):
            return None

        list_action = re.search(
            r"\b(?:list|enumerate|extract|show|return)\b",
            query,
            re.IGNORECASE,
        )
        list_question = re.search(
            r"\b(?:what|which)\s+(?:are|items?|points?|situations?)\b",
            query,
            re.IGNORECASE,
        )
        return "High priority" if list_action or list_question else None

    @staticmethod
    def _asks_for_resource_list(query: str) -> bool:
        return any(
            re.search(pattern, query, re.IGNORECASE)
            for pattern in (
                r"\b(?:list|enumerate|extract|show|return|identify)\s+"
                r"(?:(?:me|all|the|every|each|any)\s+)*resources?\b",
                r"\b(?:list|enumerate|extract|show|return|identify)\s+"
                r"(?:(?:me|all|the|every|each|any)\s+)*"
                r"resource\s+requirements?\b",
                r"\b(?:what|which)\s+(?:(?:are|is)\s+)?"
                r"(?:(?:the|all|any)\s+)?resources?\b",
                r"\b(?:what|which)\s+(?:(?:are|is)\s+)?"
                r"(?:the\s+)?resource\s+requirements?\b",
                r"\bresource\s+list\b|\blist\s+of\s+resources?\b",
            )
        )

    @staticmethod
    def requires_contact_card_status_count_extraction(query: str) -> bool:
        return bool(
            re.search(r"\b(?:how\s+many|count|number\s+of)\b", query, re.IGNORECASE)
            and re.search(
                r"\b(?:people|persons?|contact\s+cards?|households?)\b",
                query,
                re.IGNORECASE,
            )
            and re.search(
                r"\b(?:confirmed|verified)\b",
                query,
                re.IGNORECASE,
            )
            and re.search(r"\bpending\b", query, re.IGNORECASE)
        )

    @staticmethod
    def requires_attendance_count_extraction(query: str) -> bool:
        return bool(
            re.search(r"\b(?:teams?|groups?|names?)\b", query, re.IGNORECASE)
            and re.search(
                r"\b(?:names?|individual|each|how\s+many|counts?)\b",
                query,
                re.IGNORECASE,
            )
            and re.search(
                r"\b(?:total|combined|calculate|sum)\b",
                query,
                re.IGNORECASE,
            )
            and re.search(
                r"\b(?:participants?|present|accounted|attendance)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def requires_safety_evidence_extraction(query: str) -> bool:
        if LLMModelManager.requires_contact_card_status_count_extraction(query):
            return False
        return bool(
            re.search(
                r"\b(?:safety|safe|unsafe|risk|hazard|verify|verified|verification|"
                r"confirm|confirmed|confirmation|authorize|authorized|authorization|"
                r"authorise|authorised|authorisation|approval|approved|reliable|"
                r"reliability|trustworthy)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _direct_safety_note_request(query: str) -> bool:
        return bool(
            re.search(
                r"\bwhat\s+(?:does|do)\s+(?:the\s+)?(?:important\s+)?"
                r"safety\s+note\s+(?:say|state|contain|include)\s*[?.!]*$",
                query,
                re.IGNORECASE,
            )
            or re.search(
                r"\b(?:tell\s+me\s+about|what\s+is\s+in|summari[sz]e|explain|"
                r"describe|outline)\s+(?:the\s+)?(?:important\s+)?"
                r"safety\s+note\s*[?.!]*$",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _references_safety_note(query: str) -> bool:
        return bool(
            re.search(
                r"\b(?:important\s+)?safety\s+note\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _requested_list_count(query: str) -> Optional[int]:
        number_words = {
            "one": 1,
            "two": 2,
            "three": 3,
            "four": 4,
            "five": 5,
            "six": 6,
            "seven": 7,
            "eight": 8,
            "nine": 9,
            "ten": 10,
        }
        number_pattern = r"(?:\d+|" + "|".join(number_words) + r")"
        match = re.search(
            rf"\ball\s+(?P<count>{number_pattern})\b",
            query,
            re.IGNORECASE,
        ) or re.search(
            rf"\b(?P<count>{number_pattern})\s+"
            r"(?:(?:high[\s-]+priority)\s+)?"
            r"(?:items?|points?|situations?)\b",
            query,
            re.IGNORECASE,
        )
        if not match:
            return None

        value = match.group("count").casefold()
        count = number_words.get(value)
        if count is None:
            count = int(value)
        return count if count > 0 else None

    @staticmethod
    def requires_resource_comparison_extraction(query: str) -> bool:
        return bool(
            re.search(r"\b(?:compare|contrast)\b", query, re.IGNORECASE)
            and re.search(
                r"\b(?:resources?|inventor(?:y|ies)|resource\s+requirements?)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def requires_source_identification_extraction(query: str) -> bool:
        if LLMModelManager.requires_source_boundary_extraction(query):
            return False
        return bool(
            re.search(
                r"^\s*which\s+(?:document|source)\s+"
                r"(?:mentions?|contains?|lists?|describes?|includes?)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def requires_source_boundary_extraction(query: str) -> bool:
        return bool(
            re.search(
                r"\b(?:does|do|can|could)\s+.{1,100}\b(?:document|source)\s+"
                r"(?:establish(?:es|ed)?|prove(?:s|d)?|confirm(?:s|ed)?|"
                r"show(?:s|ed)?|support(?:s|ed)?|contain(?:s|ed)?|"
                r"include(?:s|d)?|mention(?:s|ed)?)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def requires_current_fact_extraction(query: str) -> bool:
        return bool(
            re.search(
                r"\b(?:current(?:ly)?|right\s+now|real[\s-]?time|latest)\b",
                query,
                re.IGNORECASE,
            )
            and re.search(
                r"\b(?:magnitude|measurements?|water\s+levels?|temperature|"
                r"pressure|wind\s+speed|resource\s+availability|status|conditions?)\b",
                query,
                re.IGNORECASE,
            )
        )

    @classmethod
    def requires_full_document_text(cls, query: str) -> bool:
        query_lower = query.casefold()
        if (
            cls.requires_contact_card_status_count_extraction(query)
            or cls.requires_attendance_count_extraction(query)
            or cls.requires_source_identification_extraction(query)
            or cls.requires_resource_comparison_extraction(query)
            or cls.requires_source_boundary_extraction(query)
            or cls.requires_current_fact_extraction(query)
        ):
            return True
        if cls._requested_high_priority_list_heading(query):
            return True
        if all(
            term in query_lower
            for term in ("hospital", "name", "shelter", "address")
        ):
            return True
        if (
            re.search(r"\bwater\s+levels?\b", query_lower)
            and re.search(
                r"\b(?:exact|precise|numeric|measurement|how high)\b",
                query_lower,
            )
        ):
            return True
        action_requested = re.search(
            r"\b(?:extract|list|return|show|identify|provide|enumerate|all|what|which)\b",
            query,
            re.IGNORECASE,
        )
        if not action_requested:
            return False
        if cls._requested_heading(query):
            return True
        return "resource" in query_lower

    @staticmethod
    def _section_heading_pattern(heading: str):
        words = re.findall(r"[a-z0-9]+", heading.casefold())
        if not words:
            raise ValueError("heading must contain at least one alphanumeric word.")
        heading_pattern = r"\W+".join(re.escape(word) for word in words)
        return re.compile(
            r"^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?"
            + heading_pattern
            + r"\b",
            re.IGNORECASE,
        )

    @staticmethod
    def _is_section_heading(line: str) -> bool:
        stripped = line.strip()
        if not stripped:
            return False
        if re.match(r"^[-*•]\s+", stripped):
            return False

        numbered = re.match(
            r"^\s*\d+(?:\.\d+)*[.)]?\s+(.+?)\s*$",
            stripped,
        )
        if numbered:
            title = numbered.group(1)
            return title.isupper() or title.endswith(":")
        return (
            stripped.isupper()
            or stripped.endswith(":")
            or (
                len(stripped.split()) > 1
                and all(word.istitle() for word in stripped.split())
            )
        )

    @staticmethod
    def _section_intro(line: str) -> bool:
        return bool(
            re.search(
                r"\b(?:include|includes|following|listed|required|requirements)\b",
                line,
                re.IGNORECASE,
            )
        )

    @classmethod
    def _extract_bullets_under_heading(cls, document_text: str, heading: str) -> List[str]:
        heading_pattern = cls._section_heading_pattern(heading)
        bullet_pattern = re.compile(r"(?<!\S)(?:[-*•]|\(\d+\)|\d+[.)])\s+")
        lines = document_text.splitlines()
        heading_index = None
        first_line_remainder = ""

        for index, line in enumerate(lines):
            match = heading_pattern.match(line)
            if match:
                heading_index = index
                first_line_remainder = line[match.end():]
                break
        if heading_index is None:
            return []

        bullets = []
        for index in range(heading_index, len(lines)):
            line = first_line_remainder if index == heading_index else lines[index]
            stripped = line.strip()
            if not stripped:
                continue
            if index == heading_index and re.fullmatch(r"[:\-–—]+", stripped):
                continue

            if index != heading_index and cls._is_section_heading(line):
                if not bullets and cls._section_intro(stripped):
                    continue
                break

            markers = list(bullet_pattern.finditer(line))
            if markers:
                for marker_index, marker in enumerate(markers):
                    end = (
                        markers[marker_index + 1].start()
                        if marker_index + 1 < len(markers)
                        else len(line)
                    )
                    item = line[marker.start():end].strip()
                    if item:
                        bullets.append(item)
                continue

            if bullets:
                if line[:1].isspace():
                    bullets[-1] = f"{bullets[-1]}\n{stripped}"
                    continue
                break
            if cls._is_section_heading(line) and not cls._section_intro(stripped):
                break

        return bullets

    @classmethod
    def _extract_text_under_heading(cls, document_text: str, heading: str) -> str:
        heading_pattern = cls._section_heading_pattern(heading)
        lines = document_text.splitlines()
        heading_index = None
        first_line_remainder = ""

        for index, line in enumerate(lines):
            match = heading_pattern.match(line)
            if match:
                heading_index = index
                first_line_remainder = line[match.end():].strip(" :\t-–—")
                break
        if heading_index is None:
            return ""

        section_lines = []
        if first_line_remainder:
            section_lines.append(first_line_remainder)
        for line in lines[heading_index + 1:]:
            if cls._is_section_heading(line):
                break
            if line.strip():
                section_lines.append(line.strip())
        return "\n".join(section_lines)

    @classmethod
    def _answer_from_safety_evidence(cls, query: str, document_text: str) -> str:
        insufficient_evidence = (
            "The selected document does not contain enough information to answer."
        )
        safety_note_reference = cls._references_safety_note(query)
        evidence_text = document_text
        if safety_note_reference:
            evidence_text = ""
            for heading in ("IMPORTANT SAFETY NOTE", "SAFETY NOTE"):
                section_text = cls._extract_text_under_heading(
                    document_text,
                    heading,
                )
                if section_text:
                    evidence_text = section_text
                    break
            if not evidence_text:
                return insufficient_evidence
            if cls._direct_safety_note_request(query):
                return "The document states: " + " ".join(evidence_text.split())

        query_tokens = set(cls._text_tokens(query))
        content_terms = {
            token
            for token in query_tokens
            if len(token) >= 2
            and token not in _GENERIC_QUERY_WORDS
            and not token.replace(".", "").isdigit()
        }
        intent_groups = (
            {"safety", "safe", "unsafe", "risk", "hazard"},
            {"verify", "verified", "verification", "confirm", "confirmed", "confirmation"},
            {
                "authorize",
                "authorized",
                "authorization",
                "authorise",
                "authorised",
                "authorisation",
                "approve",
                "approved",
                "approval",
                "permission",
            },
            {"reliable", "reliability", "trustworthy"},
        )
        requested_intent_groups = [
            group for group in intent_groups if query_tokens.intersection(group)
        ]
        if not content_terms or not requested_intent_groups:
            return insufficient_evidence

        def matches_query_term(term: str, sentence_tokens: set[str]) -> bool:
            if cls._token_matches_context(term, sentence_tokens):
                return True
            return any(
                term in group
                and any(
                    cls._token_matches_context(group_term, sentence_tokens)
                    for group_term in group
                )
                for group in intent_groups
            )

        relevant_sentences = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n", evidence_text):
            sentence = sentence.strip()
            if not sentence:
                continue
            sentence_tokens = set(cls._text_tokens(sentence))
            matching_terms = {
                term
                for term in content_terms
                if matches_query_term(term, sentence_tokens)
            }
            has_intent_evidence = any(
                any(matches_query_term(term, sentence_tokens) for term in group)
                for group in requested_intent_groups
            )
            if safety_note_reference and matching_terms:
                relevant_sentences.append(sentence)
            elif (
                len(matching_terms) >= (1 if len(content_terms) == 1 else 2)
                and has_intent_evidence
            ):
                relevant_sentences.append(sentence)

        if not relevant_sentences:
            return insufficient_evidence
        return "The document states: " + " ".join(dict.fromkeys(relevant_sentences))

    @classmethod
    def _answer_from_context(cls, query: str, document_text: str) -> str:
        query_lower = query.casefold()
        priority_heading = cls._requested_high_priority_list_heading(query)
        if priority_heading:
            bullets = cls._extract_bullets_under_heading(
                document_text,
                priority_heading,
            )
            requested_count = cls._requested_list_count(query)
            if not bullets or (
                requested_count is not None
                and len(bullets) != requested_count
            ):
                return (
                    "The selected document does not contain the complete "
                    f"requested list under '{priority_heading}'."
                )
            return (
                f"Extracted from the selected document under {priority_heading}:\n"
                + "\n".join(bullets)
            )

        if (
            cls.requires_safety_evidence_extraction(query)
            and not cls._asks_for_resource_list(query)
        ):
            return cls._answer_from_safety_evidence(query, document_text)

        heading = cls._requested_heading(query)
        if heading:
            bullets = cls._extract_bullets_under_heading(document_text, heading)
            if bullets:
                return f"Extracted from the selected document under {heading}:\n" + "\n".join(
                    bullets
                )
            return (
                f"The selected document does not contain a non-empty list under "
                f"'{heading}'."
            )

        if cls._asks_for_resource_list(query):
            bullets = cls._extract_bullets_under_heading(
                document_text,
                "RESOURCE REQUIREMENTS",
            )
            if bullets:
                return "The document lists these potential resources:\n" + "\n".join(
                    bullets
                )
            return (
                "The selected document does not contain a non-empty list under "
                "'RESOURCE REQUIREMENTS'."
            )

        if all(
            term in query_lower
            for term in ("hospital", "name", "shelter", "address")
        ):
            hospital_names = re.findall(
                r"\b([A-Z][A-Za-z0-9.'-]*(?:\s+[A-Z][A-Za-z0-9.'-]*){0,3}"
                r"\s+(?:Hospital|Medical Center))\b",
                document_text,
            )
            addresses = re.findall(
                r"\baddress\s*[:\-]\s*([^.;\n]+)",
                document_text,
                re.IGNORECASE,
            )
            hospital_result = (
                "Hospital names listed: " + ", ".join(dict.fromkeys(hospital_names)) + "."
                if hospital_names
                else "Hospital names are not specified in the selected document."
            )
            address_result = (
                "Shelter addresses listed: " + ", ".join(dict.fromkeys(addresses)) + "."
                if addresses
                else "Shelter addresses are not specified in the selected document."
            )
            return f"{hospital_result} {address_result}"

        asks_exact_water_level = (
            re.search(r"\bwater\s+levels?\b", query_lower)
            and re.search(r"\b(?:exact|precise|numeric|measurement|how high)\b", query_lower)
        )
        if asks_exact_water_level:
            for sentence in re.split(r"(?<=[.!?])\s+|\n", document_text):
                if not re.search(r"\bwater\s+levels?\b", sentence, re.IGNORECASE):
                    continue
                if re.search(
                    r"\b\d+(?:[.,]\d+)?\s*(?:m|meters?|cm|centimeters?|ft|feet)\b",
                    sentence,
                    re.IGNORECASE,
                ):
                    return f"The document states: {sentence.strip()}"
            return (
                "The selected document does not provide an exact numeric "
                "water-level measurement."
            )

        return "The selected document does not contain enough information to answer."

    def fallback_synthesizer(self, query: str, context: str) -> str:
        """
        Answer simple document questions by extracting supported text only.
        """
        insufficient_evidence = (
            "The retrieved passages do not contain enough information to answer "
            "this question reliably."
        )
        if not isinstance(context, str) or not context.strip():
            return insufficient_evidence

        if not self._query_addressed_by_context(query, context):
            return insufficient_evidence

        query_tokens = {
            token for token in self._text_tokens(query)
            if len(token) >= 2 and token not in _GENERIC_QUERY_WORDS
        }
        relevant_paragraphs = []
        for paragraph in re.split(r"\n\s*\n", context.strip()):
            lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
            if not lines:
                continue

            body_lines = lines
            if re.match(r"^\[Source:\s*[^\]]+\]$", lines[0]):
                body_lines = lines[1:]
            body_text = " ".join(body_lines).strip()
            if not body_text:
                continue

            selected_sentences = []
            for sentence in re.split(r"(?<=[.!?])\s+", body_text):
                sentence = sentence.strip()
                if not sentence:
                    continue
                sentence_tokens = set(self._text_tokens(sentence))
                matching_tokens = {
                    token
                    for token in query_tokens
                    if self._token_matches_context(token, sentence_tokens)
                }
                required_matches = 1 if len(query_tokens) == 1 else 2
                if len(matching_tokens) >= required_matches:
                    selected_sentences.append(sentence)

            if selected_sentences:
                relevant_paragraphs.extend(selected_sentences)

        if not relevant_paragraphs:
            return insufficient_evidence

        return "The retrieved document states:\n" + "\n".join(
            f"- {sentence}" for sentence in dict.fromkeys(relevant_paragraphs)
        )
