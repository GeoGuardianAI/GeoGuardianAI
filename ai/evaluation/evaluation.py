import unicodedata
from typing import Dict, Any, List


class RAGEvaluator:
    @staticmethod
    def extract_keywords(text: str) -> List[str]:
        """
        Extracts distinct Unicode keywords, ignoring common English stop words.
        """
        if not isinstance(text, str) or not text:
            return []

        words = []
        current = []
        for character in unicodedata.normalize("NFC", text).casefold():
            if character.isalnum() or unicodedata.category(character).startswith("M"):
                current.append(character)
            elif current:
                words.append("".join(current))
                current = []
        if current:
            words.append("".join(current))

        stopwords = {
            "about", "above", "after", "again", "against", "all", "am", "an", "and",
            "any", "are", "arent", "as", "at", "be", "because", "been", "before",
            "being", "below", "between", "both", "but", "by", "cant", "cannot",
            "could", "did", "didnt", "do", "does", "doesnt", "doing", "dont", "down",
            "during", "each", "few", "for", "from", "further", "had", "hadnt", "has",
            "hasnt", "have", "havent", "having", "he", "her", "here", "hers", "herself",
            "him", "himself", "his", "how", "if", "in", "into", "is", "isnt", "it", "its",
            "itself", "more", "most", "must", "my", "myself", "no", "nor", "not", "of",
            "off", "on", "once", "only", "or", "other", "our", "ours", "ourselves",
            "out", "over", "own", "same", "she", "should", "some", "such", "than", "that",
            "the", "their", "theirs", "them", "themselves", "then", "there", "these",
            "they", "this", "those", "through", "to", "too", "under", "until", "up",
            "very", "was", "wasnt", "we", "were", "werent", "what", "when", "where",
            "which", "while", "who", "whom", "why", "with", "would", "you", "your",
            "yours", "yourself", "yourselves"
        }
        return list(dict.fromkeys(
            word for word in words if len(word) >= 3 and word not in stopwords
        ))

    @classmethod
    def evaluate(cls, query: str, context: str, response: str, latency_ms: float) -> Dict[str, Any]:
        """
        Computes heuristic keyword-overlap metrics, not semantic evaluation or
        proof of factual accuracy.
        """
        query_keywords = set(cls.extract_keywords(query))
        context_keywords = set(cls.extract_keywords(context))
        response_keywords = set(cls.extract_keywords(response))

        groundedness = (
            len(response_keywords & context_keywords) / len(response_keywords)
            if response_keywords and context_keywords else 0.0
        )
        relevance = (
            len(query_keywords & response_keywords) / len(query_keywords)
            if query_keywords and response_keywords else 0.0
        )
        recall = (
            len(query_keywords & context_keywords) / len(query_keywords)
            if query_keywords and context_keywords else 0.0
        )

        groundedness_score = round(groundedness * 100.0, 1)
        relevance_score = round(relevance * 100.0, 1)
        recall_score = round(recall * 100.0, 1)

        return {
            "groundedness_score": groundedness_score,
            "relevance_score": relevance_score,
            "context_recall_score": recall_score,
            "latency_ms": round(latency_ms, 2),
            "status": "PASS" if groundedness_score > 70 else "WARNING"
        }
