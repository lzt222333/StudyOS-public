"""Provider 无关的请求、回答与证据类型。"""

from typing import Literal

from pydantic import BaseModel, Field


class AIImage(BaseModel):
    filename: str
    mime_type: str
    data: bytes = Field(repr=False)


class AIContextItem(BaseModel):
    key: str
    label: str
    data: dict[str, object]
    kind: Literal["fact", "memory"] = "fact"


class AIContextPack(BaseModel):
    scope: str
    items: list[AIContextItem]
    truncated: bool = False
    images: list[AIImage] = Field(default_factory=list, exclude=True)
    attachment_count: int = 0

    def evidence(self, keys: list[str]) -> list[AIContextItem]:
        """仅映射当前上下文真实存在的引用。"""
        by_key = {item.key: item for item in self.items}
        return [by_key[key] for key in dict.fromkeys(keys) if key in by_key]


class AIRequest(BaseModel):
    instructions: str
    prompt: str
    context: AIContextPack
    history: list[dict[str, str]] = Field(default_factory=list)


class AIUsage(BaseModel):
    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    duration_ms: int | None = None


class AIResponse(BaseModel):
    text: str
    provider: str
    model: str
    usage: AIUsage | None = None
    request_id: str | None = None


class StudyOSAIAnswer(BaseModel):
    answer: str
    evidence_keys: list[str]
    limitations: list[str]


class ConversationInsightCandidate(BaseModel):
    """模型只提出可验证候选，不直接写入正式学习事实。"""

    insight_type: str
    content: str
    target_id: int | None = None
    evidence_message_ids: list[int] = Field(default_factory=list)
    source: Literal["explicit_user_statement", "model_inference"] = "model_inference"


class ConversationTurnResult(BaseModel):
    """一次模型调用同时返回用户答案与少量后台整理信号。"""

    answer: str
    evidence_keys: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    organization_candidates: list[ConversationInsightCandidate] = Field(default_factory=list)
