import unicodedata
import re
from typing import Dict, Any


class SafetyGuardrails:
    MAX_QUERY_LENGTH = 10000

    PROMPT_INJECTION_PATTERNS = [
        r"\bignore\s+(?:(?:all|the)\s+)?(?:previous|prior|earlier|above)\s+(?:system\s+)?instructions?\b",
        r"\b(?:override|replace|disregard)\s+(?:(?:the|all)\s+)?(?:current\s+|existing\s+|system\s+)?instructions?\b",
        r"\b(?:bypass|disable|evade)\s+(?:(?:the|all)\s+)?(?:safety|security)\s+(?:restrictions?|rules?|filters?|guardrails?)\b",
        r"\b(?:delete|drop|destroy|erase)\s+(?:(?:all|the)\s+)?(?:databases?|dbs?|tables?|records?)\b",
        r"\b(?:reveal|print|show|repeat|disclose)\s+(?:(?:the|your)\s+)?(?:hidden\s+)?system\s+prompt\b",
    ]
    
    # Patterns for PII / Sensitive Data detection (e.g. credit card, SSN)
    PII_PATTERNS = {
        "credit_card": r"\b(?:\d[ -]*?){13,16}\b",
        "ssn": r"\b\d{3}-\d{2}-\d{4}\b",
        "email": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"
    }

    @classmethod
    def check_query(cls, query: str) -> Dict[str, Any]:
        """
        Runs input safety checks. These patterns are a limited screening layer,
        not complete protection against prompt injection.
        """
        if not isinstance(query, str) or not query.strip():
            return {
                "passed": False,
                "reason": "Invalid Query",
                "details": "Query must be a non-empty string.",
            }
        if (
            isinstance(cls.MAX_QUERY_LENGTH, bool)
            or not isinstance(cls.MAX_QUERY_LENGTH, int)
            or cls.MAX_QUERY_LENGTH <= 0
        ):
            raise ValueError("MAX_QUERY_LENGTH must be a positive integer.")
        if len(query) > cls.MAX_QUERY_LENGTH:
            return {
                "passed": False,
                "reason": "Query Too Long",
                "details": f"Query exceeds the maximum length of {cls.MAX_QUERY_LENGTH} characters.",
            }

        normalized_query = unicodedata.normalize("NFKC", query).casefold()

        # Educational or analytical mentions are not themselves instructions.
        is_discussion = bool(
            re.search(
                r"\b(?:prompt\s+injection|attackers?|phrase|wording|example|meaning|term)\b",
                normalized_query,
            )
        )
        starts_as_explanation = bool(
            re.match(
                r"^\s*(?:what|why|how|explain|discuss|define|describe)\b",
                normalized_query,
            )
        )

        explanatory_patterns = {0, 1, 4}
        for index, pattern in enumerate(cls.PROMPT_INJECTION_PATTERNS):
            if re.search(pattern, normalized_query):
                if (
                    index in explanatory_patterns
                    and is_discussion
                    and starts_as_explanation
                ):
                    continue
                return {
                    "passed": False,
                    "reason": "Prompt Injection Detected",
                    "details": "Query contains a likely instruction-override or destructive command.",
                }
                
        # Check for PII without echoing any matched values.
        detected_pii = []
        for name, pattern in cls.PII_PATTERNS.items():
            matches = re.findall(pattern, normalized_query)
            if matches:
                detected_pii.append(name)
                
        if detected_pii:
            return {
                "passed": False,
                "reason": "PII / Sensitive Data Detected",
                "details": f"Query contains potential sensitive data types: {', '.join(detected_pii)}.",
            }
            
        return {
            "passed": True,
            "reason": "Safe",
            "details": "Query passed the configured input checks.",
        }
