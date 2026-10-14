"""Fixed-window text chunking for the ingestion pipeline (stage 4 of 6)."""

from __future__ import annotations

DEFAULT_CHUNK_SIZE = 800
DEFAULT_OVERLAP = 100


def chunk_text(text: str, *, size: int = DEFAULT_CHUNK_SIZE, overlap: int = DEFAULT_OVERLAP) -> list[str]:
    """
    Split `text` into overlapping windows of roughly `size` characters.

    Each window's right edge is nudged forward to the next whitespace
    (within a 50-char lookahead) so chunks don't split mid-word — not
    sentence-aware, but a real, deterministic rule rather than a stub.
    `overlap` characters of context carry into the next chunk so a fact
    sitting on a chunk boundary isn't lost to retrieval entirely.
    """
    text = text.strip()
    if not text:
        return []
    if size <= 0:
        raise ValueError("size must be positive")
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")

    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            next_space = text.find(" ", end, end + 50)
            if next_space != -1:
                end = next_space
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = end - overlap
    return chunks
