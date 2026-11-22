import os
import re
import urllib.request
import json
import unicodedata
from typing import Dict, Any, List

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
        self.model_name = "Llama-3 (Local)"
        self.gemini_key = os.getenv("GEMINI_API_KEY")
        
    def set_model(self, model_name: str):
        self.model_name = model_name

    def call_ollama(self, prompt: str) -> str:
        url = "http://localhost:11434/api/generate"
        data = {
            "model": "llama3",
            "prompt": prompt,
            "stream": False
        }
        req = urllib.request.Request(
            url, 
            data=json.dumps(data).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST'
        )
        # 1-second timeout to check if ollama is running
        with urllib.request.urlopen(req, timeout=1.5) as response:
            res = json.loads(response.read().decode('utf-8'))
            return res.get("response", "")

    def call_gemini(self, prompt: str) -> str:
        # Call Gemini API via simple REST call to avoid library dependency issues
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={self.gemini_key}"
        data = {
            "contents": [{"parts": [{"text": prompt}]}]
        }
        req = urllib.request.Request(
            url, 
            data=json.dumps(data).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST'
        )
        with urllib.request.urlopen(req) as response:
            res = json.loads(response.read().decode('utf-8'))
            return res['candidates'][0]['content']['parts'][0]['text']

    def generate_response(self, query: str, context: str, history: List[Dict[str, str]] = None) -> str:
        """
        Generates a RAG response based on the query and context, checking API and local fallbacks.
        """
        # Format the system prompt with context and history
        history_str = ""
        if history:
            for msg in history:
                role = "User" if msg["role"] == "user" else "Assistant"
                history_str += f"{role}: {msg['content']}\n"
                
        prompt = f"""
System: You are GeoGuardian AI, a critical disaster management and response assistant.
You must answer the user's questions strictly using the provided SOP context. If the context does not contain the answer, say "According to official SOPs, this information is not registered."

Context:
{context}

Conversation History:
{history_str}

User: {query}
Assistant:
"""

        # 1. Try Gemini if key is provided
        if self.gemini_key:
            try:
                return self.call_gemini(prompt)
            except Exception as e:
                print(f"[LLM] Gemini call failed: {e}. Trying Ollama.")

        # 2. Try Local Ollama Llama 3
        try:
            return self.call_ollama(prompt)
        except Exception:
            # Fallback to local rule-based context synthesizer
            return self.fallback_synthesizer(query, context)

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

    def fallback_synthesizer(self, query: str, context: str) -> str:
        """
        Returns relevant retrieved passages without adding unsupported information.
        """
        insufficient_evidence = (
            "The available indexed documents do not contain sufficient evidence "
            "to answer this query."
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

            source_header = ""
            body_lines = lines
            if re.match(r"^\[Source:\s*[^\]]+\]$", lines[0]):
                source_header = lines[0]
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
                if any(
                    self._token_matches_context(token, sentence_tokens)
                    for token in query_tokens
                ):
                    selected_sentences.append(sentence)

            if selected_sentences:
                paragraph_lines = []
                if source_header:
                    paragraph_lines.append(source_header)
                paragraph_lines.extend(selected_sentences)
                relevant_paragraphs.append("\n".join(paragraph_lines))

        if not relevant_paragraphs:
            return insufficient_evidence

        return "### Retrieved Evidence\n\n" + "\n\n".join(relevant_paragraphs)
