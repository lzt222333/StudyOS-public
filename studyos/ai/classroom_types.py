"""课堂总结的 Provider 无关结构化输出。"""

from typing import Literal

from pydantic import BaseModel, Field


class MemoryCandidate(BaseModel):
    type: Literal["course", "knowledge_point", "episode"]
    target_id: int | None = None
    content: str
    reason: str
    evidence_keys: list[str] = Field(default_factory=list)


class ClassSessionSummary(BaseModel):
    session_summary: str
    topics: list[str] = Field(default_factory=list)
    questions_asked: list[str] = Field(default_factory=list)
    resolved_points: list[str] = Field(default_factory=list)
    unresolved_points: list[str] = Field(default_factory=list)
    new_content: list[str] = Field(default_factory=list)
    mistake_findings: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    memory_candidates: list[MemoryCandidate] = Field(default_factory=list)
    evidence_keys: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
