"""
llm — the internal AI gateway.

Every call to the LLM/embedding/vision provider anywhere in the project
goes through these three functions, never directly to an SDK. This is a
stub (Week 2 of the Development Implementation Plan): signatures are
final so ingestion/chat/evaluation can be written against them starting
Week 3, but no real provider call is wired yet — that happens in Week 3
when a real OPENAI_API_KEY / GOOGLE_GEMINI_API_KEY is available
(Manual Research & Data Collection Guide, Section 7).

The provider is swappable by configuration alone (NFR-020): see
config.settings.base.LLM_DEFAULT_PROVIDER. No app above this one ever
imports openai/google.generativeai directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class LLMNotConfiguredError(RuntimeError):
    """Raised when a provider call is attempted before Week 3's real wiring."""


@dataclass
class GenerationResult:
    text: str
    provider: str
    model: str
    citations: list[str] = field(default_factory=list)


@dataclass
class EmbeddingResult:
    vector: list[float]
    provider: str
    model: str
    dimensions: int = 0


@dataclass
class VisionAnalysisResult:
    text: str
    provider: str
    model: str
    confidence: float = 0.0


def generate_text(
    prompt: str, *, context: str | None = None, course_id: int | None = None
) -> GenerationResult:
    """
    Generate a grounded text answer.

    Callers (chat's RAG path, evaluation's rubric extraction, scheduler's
    conflict explanation) pass the already-retrieved `context` — this
    function never does its own retrieval, per the chatbot's
    citation-only / refuse-with-escalation guardrail (Chatbot Spec §4).
    """
    raise LLMNotConfiguredError(
        "llm.generate_text() is a Week 2 stub — real provider wiring lands "
        "in Week 3 once an LLM_DEFAULT_PROVIDER API key is configured."
    )


def generate_embedding(text: str) -> EmbeddingResult:
    """Embed `text` for storage in ingestion.Chunk (pgvector) or for a query vector."""
    raise LLMNotConfiguredError(
        "llm.generate_embedding() is a Week 2 stub — real provider wiring "
        "lands in Week 4 alongside the ingestion pipeline."
    )


def analyze_image(image_path: str, *, instruction: str | None = None) -> VisionAnalysisResult:
    """
    Vision analysis for scanned/handwritten material (ingestion OCR) and
    homework/exam-paper evaluation (evaluation app).
    """
    raise LLMNotConfiguredError(
        "llm.analyze_image() is a Week 2 stub — real provider wiring lands "
        "in Week 4 (ingestion OCR) / Week 7 (homework evaluation)."
    )
