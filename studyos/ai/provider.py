"""AI Provider 抽象和面向界面的错误。"""

from typing import Protocol, TypeVar

from pydantic import BaseModel

from studyos.ai.types import AIRequest, AIResponse


T = TypeVar("T", bound=BaseModel)


class AIError(Exception):
    """不向界面泄漏 SDK 错误详情。"""


class AIConfigurationError(AIError):
    pass


class AIAuthenticationError(AIError):
    pass


class AITimeoutError(AIError):
    pass


class AIRateLimitError(AIError):
    pass


class AIProviderError(AIError):
    pass


class AIConnectionError(AIError):
    pass


class AIInvalidRequestError(AIError):
    pass


class AIVisionNotSupportedError(AIError):
    pass


class AIImageFormatError(AIError):
    pass


class AIStructuredOutputError(AIError):
    pass


class AIRefusalError(AIError):
    pass


class AIProvider(Protocol):
    def generate_text(self, request: AIRequest) -> AIResponse: ...

    def generate_structured(self, request: AIRequest, response_model: type[T]) -> T: ...


def friendly_ai_error(error: AIError) -> str:
    """将统一异常转换为简短中文提示。"""
    return {
        AIConfigurationError: "AI 尚未配置，请检查 API Key 和模型。",
        AIAuthenticationError: "AI 认证失败，请检查 API Key。",
        AITimeoutError: "AI 请求超时，请稍后重试。",
        AIRateLimitError: "AI 请求过于频繁，请稍后重试。",
        AIConnectionError: "AI 连接失败，请检查网络后重试。",
        AIInvalidRequestError: "AI 请求格式无效，请检查当前模型和输入。",
        AIVisionNotSupportedError: "当前选择的 DeepSeek 模型不支持图片输入。请改用 deepseek-flash，或移除图片后重试。",
        AIImageFormatError: "图片格式不受支持，请使用 JPEG、PNG、GIF 或 WEBP。",
        AIStructuredOutputError: "AI 返回的结构化结果无法验证，请重试。",
        AIRefusalError: "AI 未能完成这次请求，请调整问题后重试。",
    }.get(type(error), "AI 请求失败，请稍后重试。")
