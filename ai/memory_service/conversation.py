import time
import re
from collections import OrderedDict
from typing import List, Dict, Any


SESSION_ID_PATTERN = (
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)


class ConversationMemoryManager:
    def __init__(self, max_sessions: int = 1000):
        if isinstance(max_sessions, bool) or not isinstance(max_sessions, int) or max_sessions <= 0:
            raise ValueError("max_sessions must be a positive integer.")
        self.max_sessions = max_sessions
        # session_id -> list of message dicts: {role, content, timestamp}
        self.sessions: OrderedDict[str, List[Dict[str, Any]]] = OrderedDict()

    @staticmethod
    def _validate_session_id(session_id: str) -> None:
        if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
            raise ValueError("session_id must be a canonical UUID v4.")

    def add_message(self, session_id: str, role: str, content: str):
        self._validate_session_id(session_id)
        if role not in ("user", "assistant"):
            raise ValueError("role must be 'user' or 'assistant'.")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be a non-empty string.")

        if session_id not in self.sessions:
            if len(self.sessions) >= self.max_sessions:
                self.sessions.popitem(last=False)
            self.sessions[session_id] = []
        else:
            self.sessions.move_to_end(session_id)

        self.sessions[session_id].append({
            "role": role,
            "content": content,
            "timestamp": time.time()
        })
        
        # Bounded history to prevent context window explosion (keep last 12 messages)
        if len(self.sessions[session_id]) > 12:
            self.sessions[session_id] = self.sessions[session_id][-12:]

    def get_history(self, session_id: str) -> List[Dict[str, str]]:
        self._validate_session_id(session_id)
        if session_id not in self.sessions:
            return []
        self.sessions.move_to_end(session_id)
        return [
            {"role": msg["role"], "content": msg["content"]}
            for msg in self.sessions[session_id]
        ]

    def clear_session(self, session_id: str):
        self._validate_session_id(session_id)
        if session_id in self.sessions:
            self.sessions[session_id] = []
            self.sessions.move_to_end(session_id)
