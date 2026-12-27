"""官方 OpenAI Responses SDK 适配器；没有数据库依赖。"""

import base64
import logging
import time
from typing import TypeVar

from pydantic import BaseModel, ValidationError as PydanticValidationError

from studyos.ai.config import AISettings, load_ai_settings
from studyos.ai.prompts import context_text
from studyos.ai.provider import (
    AIAuthenticationError, AIConfigurationError, AIProviderError, AIRefusalError,
    AIRateLimitError, AIStructuredOutputError, AITimeoutError,
)
from studyos.ai.types import AIRequest, AIResponse, AIUsage


LOGGER = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class OpenAIProvider:
    """只执行无工具模型调用；配置和异常留在此边界。"""

    def __init__(self, settings: AISettings | None = None, client=None) -> None:
        self.settings = settings or load_ai_settings()
        if self.settings.provider != "openai" or not self.settings.api_key:
            raise AIConfigurationError("Missing OpenAI configuration")
        if not self.settings.model:
            raise AIConfigurationError("Missing AI model")
        if client is None:
            from openai import OpenAI
            client = OpenAI(api_key=self.settings.api_key, timeout=self.settings.timeout_seconds)
        self.client = client

    @staticmethod
    def _input(request: AIRequest) -> list[dict]:
        content: list[dict] = [{"type": "input_text", "text": context_text(request.context) + "\n\n" + request.prompt}]
        for image in request.context.images[:4]:
            encoded = base64.b64encode(image.data).decode("ascii")
            content.append({"type": "input_image", "image_url": f"data:{image.mime_type};base64,{encoded}"})
        history = [{"role": item["role"], "content": item["content"]}
                   for item in request.history[-20:] if item.get("role") in {"user", "assistant"}]
        return [*history, {"role": "user", "content": content}]

    @staticmethod
    def _check_refusal(response) -> None:
        for output in getattr(response, "output", []) or []:
            for part in getattr(output, "content", []) or []:
                if getattr(part, "type", None) == "refusal":
                    raise AIRefusalError("Model refused")

    @staticmethod
    def _translate(error: Exception) -> Exception:
        from openai import AuthenticationError, APITimeoutError, RateLimitError
        if isinstance(error, AuthenticationError):
            return AIAuthenticationError("Authentication failed")
        if isinstance(error, APITimeoutError):
            return AITimeoutError("Request timed out")
        if isinstance(error, RateLimitError):
            return AIRateLimitError("Rate limited")
        return AIProviderError("Provider request failed")

    def _call(self, method, request: AIRequest, **kwargs):
        started = time.monotonic()
        try:
            response = method(model=self.settings.model, instructions=request.instructions,
                              input=self._input(request), store=False, **kwargs)
            self._check_refusal(response)
            usage = getattr(response, "usage", None)
            LOGGER.info("AI action completed provider=openai model=%s duration=%.2f context_items=%d images=%d request_id=%s input_tokens=%s output_tokens=%s",
                        self.settings.model, time.monotonic() - started,
                        len(request.context.items), len(request.context.images),
                        getattr(response, "_request_id", None),
                        getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))
            return response
        except AIRefusalError:
            raise
        except PydanticValidationError as error:
            raise AIStructuredOutputError("Invalid structured output") from error
        except Exception as error:
            # SDK exception strings and tracebacks may include the upstream body.
            translated = self._translate(error)
            status = getattr(error, "status_code", None)
            if type(status) is not int or not 400 <= status <= 599:
                status = "unknown"
            LOGGER.warning("AI request failed provider=openai category=%s status=%s duration=%.2f",
                           type(translated).__name__, status, time.monotonic() - started)
            raise translated from error

    def generate_text(self, request: AIRequest) -> AIResponse:
        response = self._call(self.client.responses.create, request)
        usage = getattr(response, "usage", None)
        return AIResponse(text=response.output_text, provider="openai", model=self.settings.model,
                          usage=AIUsage(input_tokens=getattr(usage, "input_tokens", None),
                                        output_tokens=getattr(usage, "output_tokens", None)) if usage else None,
                          request_id=getattr(response, "_request_id", None))

    def generate_structured(self, request: AIRequest, response_model: type[T]) -> T:
        response = self._call(self.client.responses.parse, request, text_format=response_model)
        parsed = getattr(response, "output_parsed", None)
        if parsed is None:
            raise AIStructuredOutputError("No parsed output")
        try:
            return response_model.model_validate(parsed)
        except PydanticValidationError as error:
            raise AIStructuredOutputError("Invalid parsed output") from error
