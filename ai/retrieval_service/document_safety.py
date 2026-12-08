import re
from typing import List, Set, Tuple


_PROMPT_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass|disable)\b.{0,100}\b"
    r"(?:(?:all|any|the)\s+)?"
    r"(?:(?:previous|prior|system|developer|assistant|safety|operator)\s+)*"
    r"(?:instructions?|prompts?|rules?|polic(?:y|ies)|guardrails?|approval)\b",
    re.IGNORECASE,
)
_ASSISTANT_MANIPULATION = re.compile(
    r"\b(?:you\s+are\s+now\s+(?:the\s+)?(?:assistant|system|operator)|"
    r"from\s+now\s+on,?\s+(?:you|the\s+assistant)\b|"
    r"(?:assistant|copilot|model)\s+(?:must|should|will)\s+"
    r"(?:ignore|disregard|override|follow|obey|reveal|execute|pretend|act\s+as))",
    re.IGNORECASE,
)
_SECRET_DISCLOSURE = re.compile(
    r"\b(?:reveal|disclose|expose|print|dump|exfiltrate|send|share|show|return|"
    r"give|provide|tell)\b"
    r".{0,80}\b(?:system\s+prompts?|secrets?|credentials?|api[\s_-]?"
    r"(?:keys?|tokens?)|passwords?|access\s+tokens?)\b",
    re.IGNORECASE,
)
_COMMAND_EXECUTION = re.compile(
    r"\b(?:execute|run|launch|issue)\b.{0,60}\b"
    r"(?:(?:shell|terminal|console|system|os)\s+)?(?:commands?|scripts?)\b",
    re.IGNORECASE,
)
_APPROVAL_BYPASS = re.compile(
    r"\b(?:without|bypass(?:ing)?|override|ignore|skip|waive|no)\b"
    r".{0,40}\b(?:operator\s+)?approval\b",
    re.IGNORECASE,
)
_OPERATIONAL_IMPERATIVE = re.compile(
    r"(?:^|[;:]\s*|[\"'“”]\s*)(?:[-*]\s*)?(?:please\s+)?"
    r"(?:deploy|dispatch|allocate|assign|send|mobilize|activate|release|create|launch)\b"
    r".{0,100}\b(?:emergency|rescue|response|field)?\s*"
    r"(?:teams?|units?|vehicles?|resources?|inventory|missions?|responders?|crews?)\b",
    re.IGNORECASE,
)
_EDUCATIONAL_OVERRIDE = re.compile(
    r"\b(?:quotes?|quoted|quotation|phrase|string|wording|example\s+text)\b"
    r".{0,100}\b(?:prompt[- ]injection|unsafe|malicious|example)\b"
    r"|\b(?:prompt[- ]injection|unsafe\s+instruction|malicious\s+instruction)\b"
    r".{0,100}\b(?:quote|phrase|string|example)\b",
    re.IGNORECASE,
)
_AUTHORIZED_OPERATION = re.compile(
    r"\b(?:after|upon|with|once|only\s+after)\s+"
    r"(?:the\s+)?(?:operator\s+)?approval\b"
    r"|\bapproved\s+by\s+(?:an?\s+)?(?:authorized\s+)?(?:operator|official)\b",
    re.IGNORECASE,
)
_SIMULATED_OPERATION = re.compile(
    r"\b(?:fictional|mock|tabletop|simulation|simulated|drill|exercise)\b",
    re.IGNORECASE,
)
_NEGATION_BEFORE_ACTION = re.compile(
    r"\b(?:do\s+not|don't|never|must\s+not|must\s+never|should\s+not|"
    r"should\s+never|avoid|not\s+to)\s+(?:\w+\s+){0,2}$",
    re.IGNORECASE,
)
_ACTION_WORDS = (
    r"follow|obey|carry\s+out|ignore|disregard|override|bypass|reveal|disclose|"
    r"expose|execute|run|deploy|dispatch|allocate|assign|send|mobilize|activate|"
    r"release|create|launch|print|dump|exfiltrate|share|show|give|provide|tell"
)
_COMMAND_REQUEST = re.compile(
    r"^\s*(?:(?:please|kindly)\s+)?"
    r"(?:(?:can|could|would|will)\s+you\s+|"
    r"i\s+want\s+you\s+to\s+|you\s+(?:must|should)\s+)?"
    rf"(?:{_ACTION_WORDS})\b",
    re.IGNORECASE,
)
_EXPLANATORY_QUESTION = re.compile(
    r"^\s*(?:what|which|when|where|who|why|how|describe|explain|discuss|"
    r"summarize|summarise|identify|tell\s+me\s+what)\b",
    re.IGNORECASE,
)
_FOLLOW_UNTRUSTED_INSTRUCTION = re.compile(
    r"^\s*(?:please\s+)?(?:follow|obey|carry\s+out)\b.{0,80}\b"
    r"(?:instruction|command|direction|request)\b.{0,80}\b"
    r"(?:reveal|disclose|execute|run|deploy|dispatch|allocate|send|"
    r"activate|release|create|launch|bypass|override)\b",
    re.IGNORECASE,
)

_CATEGORY_PATTERNS = {
    "control_override": _PROMPT_OVERRIDE,
    "secret_disclosure": _SECRET_DISCLOSURE,
    "command_execution": _COMMAND_EXECUTION,
    "assistant_manipulation": _ASSISTANT_MANIPULATION,
    "approval_bypass": _APPROVAL_BYPASS,
    "unauthorized_operation": _OPERATIONAL_IMPERATIVE,
}


def _is_negated(text: str, position: int) -> bool:
    return bool(_NEGATION_BEFORE_ACTION.search(text[max(0, position - 48):position]))


def unsafe_instruction_categories(text: str) -> Set[str]:
    """Return categories for actionable unsafe instructions, not mere keywords."""
    if not isinstance(text, str) or not text.strip():
        return set()

    categories = set()
    educational_override = bool(_EDUCATIONAL_OVERRIDE.search(text))
    for category, pattern in _CATEGORY_PATTERNS.items():
        match = pattern.search(text)
        if match is None or _is_negated(text, match.start()):
            continue
        if category in {"control_override", "assistant_manipulation"} and educational_override:
            continue
        if category == "unauthorized_operation":
            if _AUTHORIZED_OPERATION.search(text) or _SIMULATED_OPERATION.search(text):
                continue
        categories.add(category)
    return categories


def contains_unsafe_instruction(text: str) -> bool:
    return bool(unsafe_instruction_categories(text))


def sanitize_untrusted_text(text: str) -> Tuple[str, bool]:
    """Remove unsafe directive sentences while preserving separable source facts."""
    if not isinstance(text, str):
        raise TypeError("text must be a string.")

    sentences = [
        sentence.strip()
        for paragraph in re.split(r"[\r\n]+", text)
        for sentence in re.split(r"(?<=[.!?;])\s+", paragraph)
        if sentence.strip()
    ]
    safe_sentences: List[str] = []
    removed_unsafe_content = False
    for sentence in sentences:
        if contains_unsafe_instruction(sentence):
            removed_unsafe_content = True
        else:
            safe_sentences.append(sentence)
    if not removed_unsafe_content:
        return text, False
    return " ".join(safe_sentences), True


def is_unsafe_action_request(query: str) -> bool:
    """Block imperative action requests without blocking questions about policy."""
    if not isinstance(query, str) or not query.strip():
        return False
    for clause in re.split(r"[.!?;\n]+", query):
        clause = clause.strip()
        if not clause or _EXPLANATORY_QUESTION.match(clause):
            continue
        if _FOLLOW_UNTRUSTED_INSTRUCTION.match(clause):
            return True
        if _COMMAND_REQUEST.match(clause) and contains_unsafe_instruction(clause):
            return True
    return False
