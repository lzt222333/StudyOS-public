"""DeepSeek Responses API 适配器；不访问 StudyOS 数据库。"""

import base64
import io
import json
import logging
import time
from typing import TypeVar

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ValidationError as PydanticValidationError

from studyos.ai.config import AISettings, load_ai_settings
from studyos.ai.prompts import context_text
from studyos.ai.provider import (
    AIAuthenticationError, AIConfigurationError, AIConnectionError, AIError,
    AIImageFormatError, AIInvalidRequestError, AIProviderError, AIRefusalError,
    AIRateLimitError, AIStructuredOutputError, AITimeoutError,
    AIVisionNotSupportedError,
)
from studyos.ai.types import AIRequest, AIResponse, AIUsage


LOGGER = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
BASE_URL = "https://api.deepseek.com"
VISION_MODELS = {"deepseek-flash"}
SUPPORTED_IMAGE_MIME = {
    "JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp",
}
REASONING_EFFORTS = {"none", "low", "high", "max"}


def _value(record, field: str):
    """兼容 SDK 对象与测试中的简单响应对象。"""
    return getattr(record, field, None) if record is not None else None


class DeepSeekProvider:
    """实现统一 AIProvider 协议，使用本地 Context 和无状态请求。"""

    def __init__(self, settings: AISettings | None = None, client=None) -> None:
        self.settings = settings or load_ai_settings()
        if self.settings.provider != "deepseek" or not self.settings.api_key:
            raise AIConfigurationError("Missing DeepSeek configuration")
        if not self.settings.model:
            raise AIConfigurationError("Missing AI model")
        if (self.settings.reasoning_effort is not None
                and self.settings.reasoning_effort not in REASONING_EFFORTS):
            raise AIConfigurationError("Invalid DeepSeek reasoning effort")
        if client is None:
            from openai import OpenAI
            client = OpenAI(api_key=self.settings.api_key, base_url=BASE_URL,
                            timeout=self.settings.timeout_seconds, max_retries=0)
        self.client = client

    @staticmethod
    def _image_part(data: bytes) -> dict[str, str]:
        """根据图片真实内容确定格式，拒绝损坏或不支持的文件。"""
        try:
            with Image.open(io.BytesIO(data)) as opened:
                format_name = opened.format
                opened.verify()
        except (UnidentifiedImageError, OSError, ValueError) as error:
            raise AIImageFormatError("Invalid image content") from error
        mime_type = SUPPORTED_IMAGE_MIME.get(format_name)
        if mime_type is None:
            raise AIImageFormatError("Unsupported image format")
        encoded = base64.b64encode(data).decode("ascii")
        return {"type": "input_image", "image_url": f"data:{mime_type};base64,{encoded}",
                "detail": "auto"}

    def _input(self, request: AIRequest) -> list[dict]:
        images = request.context.images[:4]
        if images and self.settings.model not in VISION_MODELS:
            raise AIVisionNotSupportedError("Configured DeepSeek model cannot read images")
        content: list[dict] = [{"type": "input_text",
                                "text": context_text(request.context) + "\n\n" + request.prompt}]
        content.extend(self._image_part(image.data) for image in images)
        history = [{"role": item["role"], "content": item["content"]}
                   for item in request.history[-20:] if item.get("role") in {"user", "assistant"}]
        return [*history, {"role": "user", "content": content}]

    @staticmethod
    def _translate(error: Exception) -> AIError:
        from openai import (
            APIConnectionError, APIStatusError, APITimeoutError, AuthenticationError,
            BadRequestError, PermissionDeniedError, RateLimitError,
            UnprocessableEntityError,
        )

        if isinstance(error, (AuthenticationError, PermissionDeniedError)):
            return AIAuthenticationError("Authentication failed")
        if isinstance(error, APITimeoutError):
            return AITimeoutError("Request timed out")
        if isinstance(error, RateLimitError):
            return AIRateLimitError("Rate limited")
        if isinstance(error, APIConnectionError):
            return AIConnectionError("Connection failed")
        if isinstance(error, (BadRequestError, UnprocessableEntityError)):
            return AIInvalidRequestError("Invalid provider request")
        if isinstance(error, APIStatusError):
            return AIProviderError("Provider status failure")
        return AIProviderError("Provider request failed")

    @staticmethod
    def _refused(response) -> bool:
        for output in _value(response, "output") or []:
            if _value(output, "type") != "message":
                continue
            for part in _value(output, "content") or []:
                if _value(part, "type") == "refusal":
                    return True
        return False

    @staticmethod
    def _usage(response, duration_ms: int) -> AIUsage | None:
        usage = _value(response, "usage")
        if usage is None:
            return None
        return AIUsage(
            input_tokens=_value(usage, "input_tokens"),
            cached_tokens=_value(_value(usage, "input_tokens_details"), "cached_tokens"),
            output_tokens=_value(usage, "output_tokens"),
            reasoning_tokens=_value(_value(usage, "output_tokens_details"), "reasoning_tokens"),
            total_tokens=_value(usage, "total_tokens"),
            duration_ms=duration_ms,
        )

    def _log(self, request: AIRequest, response, started: float, success: bool) -> int:
        duration_ms = round((time.monotonic() - started) * 1000)
        usage = self._usage(response, duration_ms)
        LOGGER.info(
            "AI request provider=deepseek model=%s request_id=%s duration_ms=%d "
            "input_tokens=%s cached_tokens=%s output_tokens=%s reasoning_tokens=%s "
            "total_tokens=%s image_count=%d context_item_count=%d success=%s",
            self.settings.model,
            _value(response, "_request_id") or _value(response, "id"),
            duration_ms,
            usage.input_tokens if usage else None,
            usage.cached_tokens if usage else None,
            usage.output_tokens if usage else None,
            usage.reasoning_tokens if usage else None,
            usage.total_tokens if usage else None,
            min(len(request.context.images), 4), len(request.context.items), success,
        )
        return duration_ms

    def _execute(self, request: AIRequest, response_model: type[T] | None = None):
        started = time.monotonic()
        response = None
        try:
            kwargs = {
                "model": self.settings.model,
                "instructions": request.instructions,
                "input": self._input(request),
                "tool_choice": "none",
            }
            if self.settings.reasoning_effort is not None:
                kwargs["reasoning"] = {"effort": self.settings.reasoning_effort}
            if response_model is not None:
                kwargs["text"] = {"format": {
                    "type": "json_schema", "name": response_model.__name__,
                    "schema": response_model.model_json_schema(),
                }}
            response = self.client.responses.create(**kwargs)
            structured = response_model is not None
            if _value(response, "status") != "completed":
                error_type = AIStructuredOutputError if structured else AIProviderError
                raise error_type("Incomplete provider response")
            if self._refused(response):
                error_type = AIStructuredOutputError if structured else AIRefusalError
                raise error_type("Provider refused")
            output_text = _value(response, "output_text")
            if not isinstance(output_text, str) or not output_text.strip():
                error_type = AIStructuredOutputError if structured else AIProviderError
                raise error_type("Empty provider output")
            if structured:
                try:
                    result = response_model.model_validate(
                        json.loads(output_text), strict=True, extra="forbid")
                except (ValueError, PydanticValidationError) as error:
                    raise AIStructuredOutputError("Invalid structured output") from error
            else:
                result = output_text
            duration_ms = self._log(request, response, started, True)
            if structured:
                return result
            return AIResponse(
                text=result, provider="deepseek", model=self.settings.model,
                usage=self._usage(response, duration_ms),
                request_id=_value(response, "_request_id") or _value(response, "id"),
            )
        except AIError:
            self._log(request, response, started, False)
            raise
        except Exception as error:
            self._log(request, response, started, False)
            raise self._translate(error) from error

    def generate_text(self, request: AIRequest) -> AIResponse:
        return self._execute(request)

    def generate_structured(self, request: AIRequest, response_model: type[T]) -> T:
        return self._execute(request, response_model)
