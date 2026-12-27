"""测试专用的可观察 AI Provider。"""

from pydantic import BaseModel

from studyos.ai.provider import AIRefusalError, AIStructuredOutputError, AITimeoutError
from studyos.ai.types import AIRequest, AIResponse


class FakeAIProvider:
    """固定响应、记录请求，并能模拟常见失败。"""

    def __init__(self, text: str = "测试回答", structured: BaseModel | None = None,
                 error: str | None = None) -> None:
        self.text = text
        self.structured = structured
        self.error = error
        self.requests: list[AIRequest] = []

    def _record(self, request: AIRequest) -> None:
        self.requests.append(request)
        if self.error == "timeout":
            raise AITimeoutError("Fake timeout")
        if self.error == "refusal":
            raise AIRefusalError("Fake refusal")
        if self.error == "malformed":
            raise AIStructuredOutputError("Fake malformed output")

    def generate_text(self, request: AIRequest) -> AIResponse:
        self._record(request)
        return AIResponse(text=self.text, provider="fake", model="fake")

    def generate_structured(self, request: AIRequest, response_model: type[BaseModel]) -> BaseModel:
        self._record(request)
        if self.structured is None:
            raise AIStructuredOutputError("No fake structured response")
        return response_model.model_validate(self.structured)
