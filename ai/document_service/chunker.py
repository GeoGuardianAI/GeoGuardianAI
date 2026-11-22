from typing import List, Dict, Any

class DocumentChunker:
    @staticmethod
    def chunk(text: str, chunk_size: int = 800, overlap: int = 100) -> List[Dict[str, Any]]:
        if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")
        if isinstance(overlap, bool) or not isinstance(overlap, int) or overlap < 0:
            raise ValueError("overlap must be a non-negative integer.")
        if overlap >= chunk_size:
            raise ValueError("overlap must be smaller than chunk_size.")

        if not text:
            return []
            
        chunks = []
        start = 0
        text_len = len(text)
        chunk_index = 0
        
        while start < text_len:
            end = min(start + chunk_size, text_len)
            
            # If we are not at the end of the text, back up to the nearest whitespace to avoid splitting words
            if end < text_len:
                while end > start and text[end] not in (' ', '\n', '\t'):
                    end -= 1
                if end == start:  # If no whitespace found, just force chunk size
                    end = min(start + chunk_size, text_len)
            
            chunk_text = text[start:end].strip()
            
            if len(chunk_text) > 50:  # Only index substantial chunks
                chunks.append({
                    "chunk_id": chunk_index,
                    "text": chunk_text,
                    "char_start": start,
                    "char_end": end
                })
                chunk_index += 1
                
            if end == text_len:
                break
            start = max(start + 1, end - overlap)
                
        return chunks
