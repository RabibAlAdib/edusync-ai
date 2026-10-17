"""
chat/rag.py — the real retrieval half of the RAG path (Chatbot Spec §4;
Week 6).

Week 5 shipped `handle_rag()` calling `llm.generate_text()` with no
context at all. This module is what fills that gap for real: given a
course and the student's question, embed the question and find the
closest indexed `ingestion.Chunk` rows via pgvector cosine distance.

Nothing in this file is a stub. It raises `LLMNotConfiguredError` only
because the embedding call it depends on (`llm.generate_embedding`) is
still a Week 2 stub — the retrieval logic itself (the query, the distance
threshold, the ranking) is real and runs today against whatever is
actually indexed. Until a real LLM key lands, no course has any embedded
chunks either (Week 4's ingestion pipeline stops at CHUNKED for the same
reason), so in practice this always raises for now — but the code and its
tests (which mock the embedding call) are exercising the real path, not a
placeholder one, and nothing here changes once a key is configured.

The distance cutoff is the refuse-rather-than-guess guardrail (Custom
Instruction.md rule #3) applied at retrieval time: a chunk that is
"closest of what exists" but still not actually relevant must not be
forced into the answer just because it was the best of a bad set.
"""

from __future__ import annotations

from dataclasses import dataclass

from pgvector.django import CosineDistance

from ingestion.models import Chunk
from llm.services import generate_embedding

# Cosine distance ranges 0 (identical) to 2 (opposite). Anything farther
# than this is treated as "not actually about this question" and dropped
# rather than being stuffed into the prompt as padding.
MAX_RELEVANT_DISTANCE = 0.5

TOP_K = 5


@dataclass
class RetrievedChunk:
    chunk: Chunk
    distance: float

    @property
    def citation(self) -> dict:
        return {
            "source_file": self.chunk.source_file.name,
            "chunk_id": self.chunk.pk,
        }

    @property
    def label(self) -> str:
        return f"{self.chunk.source_file.name} (chunk {self.chunk.chunk_index})"


def retrieve_relevant_chunks(*, course, query_text: str) -> list[RetrievedChunk]:
    """
    Returns up to TOP_K current, embedded chunks for `course` that are
    within MAX_RELEVANT_DISTANCE of `query_text`'s embedding, nearest
    first. An empty list means "nothing indexed is actually relevant" —
    callers must refuse and offer escalation rather than guess (Custom
    Instruction.md rule #3), not treat it as an error.

    Raises `llm.services.LLMNotConfiguredError` if the query itself can't
    be embedded yet — that is the caller's cue to fall back to the
    "not connected yet" message, same as today.
    """
    query_vector = generate_embedding(query_text).vector

    queryset = (
        Chunk.objects.filter(course=course, is_current=True, embedding__isnull=False)
        .select_related("source_file")
        .annotate(distance=CosineDistance("embedding", query_vector))
        .order_by("distance")[:TOP_K]
    )

    return [
        RetrievedChunk(chunk=chunk, distance=chunk.distance)
        for chunk in queryset
        if chunk.distance <= MAX_RELEVANT_DISTANCE
    ]


def build_context(retrieved: list[RetrievedChunk]) -> str:
    """Join retrieved chunks into the prompt context, each tagged with its citation label."""
    return "\n\n".join(f"[{item.label}]\n{item.chunk.text}" for item in retrieved)
