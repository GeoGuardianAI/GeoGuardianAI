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

        if not isinstance(text, str):
            raise TypeError("text must be a string.")
        if not text:
            return []
            
        chunks = []
        start = 0
        text_len = len(text)
        chunk_index = 0
        
        while start < text_len:
            end = min(start + chunk_size, text_len)
            paragraph_boundary = False
            
            # Prefer paragraph boundaries so headings and their bullet lists stay together.
            if end < text_len:
                boundary = text.rfind("\n\n", start + 1, end)
                if boundary > start + chunk_size // 2:
                    end = boundary
                    paragraph_boundary = True
                else:
                    next_boundary = text.find(
                        "\n\n",
                        end,
                        min(text_len, end + overlap + 2),
                    )
                    if next_boundary > start:
                        end = next_boundary
                        paragraph_boundary = True
                    else:
                        while end > start and text[end - 1] not in (" ", "\n", "\t"):
                            end -= 1
                        if end == start:
                            end = min(start + chunk_size, text_len)
            
            raw_chunk = text[start:end]
            chunk_start = start + len(raw_chunk) - len(raw_chunk.lstrip())
            chunk_end = end - (len(raw_chunk) - len(raw_chunk.rstrip()))
            chunk_text = text[chunk_start:chunk_end]
            
            if chunk_text:
                chunks.append({
                    "chunk_id": chunk_index,
                    "chunk_index": chunk_index,
                    "text": chunk_text,
                    "content": chunk_text,
                    "char_start": chunk_start,
                    "char_end": chunk_end,
                    "start_char": chunk_start,
                    "end_char": chunk_end,
                })
                chunk_index += 1
                
            if end == text_len:
                break

            if paragraph_boundary:
                start = end
                while start < text_len and text[start].isspace():
                    start += 1
            else:
                next_start = max(start + 1, end - overlap)
                boundary = text.rfind("\n\n", start + 1, next_start)
                if boundary > start:
                    next_start = boundary + 2
                else:
                    while (
                        next_start < end
                        and next_start > 0
                        and not text[next_start - 1].isspace()
                    ):
                        next_start += 1
                    while next_start < end and text[next_start].isspace():
                        next_start += 1
                start = next_start
                
        return chunks

    @staticmethod
    def chunk_pages(
        pages: List[Dict[str, Any]],
        chunk_size: int = 800,
        overlap: int = 100,
    ) -> List[Dict[str, Any]]:
        if not isinstance(pages, list):
            raise TypeError("pages must be a list of page records.")

        chunks = []
        for page_index, page in enumerate(pages):
            if not isinstance(page, dict):
                raise ValueError(f"page record at index {page_index} must be a dictionary.")
            page_number = page.get("page_number")
            if page_number is not None and (
                isinstance(page_number, bool)
                or not isinstance(page_number, int)
                or page_number <= 0
            ):
                raise ValueError(
                    f"page_number at index {page_index} must be a positive integer or None."
                )
            text = page.get("text")
            if not isinstance(text, str):
                raise ValueError(f"page text at index {page_index} must be a string.")

            page_chunks = DocumentChunker.chunk(
                text,
                chunk_size=chunk_size,
                overlap=overlap,
            )
            for page_chunk in page_chunks:
                chunk_index = len(chunks)
                page_chunk["chunk_id"] = chunk_index
                page_chunk["chunk_index"] = chunk_index
                page_chunk["page_number"] = page_number
                chunks.append(page_chunk)
        return chunks
