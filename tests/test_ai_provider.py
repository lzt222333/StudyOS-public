"""官方 SDK 适配边界测试，所有客户端均为假对象。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from openai import APITimeoutError, AuthenticationError, RateLimitError

from studyos.ai.config import AISettings, load_ai_settings
from studyos.ai.openai_provider import OpenAIProvider
from studyos.ai.provider import (AIAuthenticationError, AIConfigurationError,
                                 AIRefusalError, AIRateLimitError,
                                 AIStructuredOutputError, AITimeoutError)
from studyos.ai.types import AIContextPack, AIImage, AIRequest, StudyOSAIAnswer


def _settings(key="test-only-key", model="test-model"):
    return AISettings("openai", key, model, 90)


def _request(image=False):
    pack = AIContextPack(scope="global", items=[], images=[AIImage(
        filename="x.png", mime_type="image/png", data=b"png") ] if image else [])
    return AIRequest(instructions="测试指令", prompt="测试问题", context=pack)


def test_missing_configuration(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("STUDYOS_AI_MODEL", raising=False)
    assert not load_ai_settings().ready
    with pytest.raises(AIConfigurationError):
        OpenAIProvider(_settings(key=None), client=Mock())
    with pytest.raises(AIConfigurationError):
        OpenAIProvider(_settings(model=None), client=Mock())


def test_text_and_structured_mapping():
    parsed = StudyOSAIAnswer(answer="回答", evidence_keys=[], limitations=[])
    client = SimpleNamespace(responses=SimpleNamespace(
        create=Mock(return_value=SimpleNamespace(output_text="文本", usage=SimpleNamespace(
            input_tokens=5, output_tokens=7), output=[], _request_id="request-test")),
        parse=Mock(return_value=SimpleNamespace(output_parsed=parsed, output=[])),
    ))
    provider = OpenAIProvider(_settings(), client=client)
    text = provider.generate_text(_request(image=True))
    structured = provider.generate_structured(_request(), StudyOSAIAnswer)
    assert text.text == "文本" and text.usage.input_tokens == 5
    assert text.request_id == "request-test"
    assert structured.answer == "回答"
    kwargs = client.responses.create.call_args.kwargs
    assert kwargs["model"] == "test-model" and kwargs["store"] is False
    assert "tools" not in kwargs
    assert kwargs["input"][-1]["content"][1]["image_url"].startswith("data:image/png;base64,")
    assert client.responses.parse.call_args.kwargs["text_format"] is StudyOSAIAnswer


@pytest.mark.parametrize("sdk_error,expected", [
    (APITimeoutError(request=Mock()), AITimeoutError),
    (AuthenticationError("bad", response=Mock(status_code=401), body=None), AIAuthenticationError),
    (RateLimitError("slow", response=Mock(status_code=429), body=None), AIRateLimitError),
])
def test_error_mapping(sdk_error, expected):
    client = SimpleNamespace(responses=SimpleNamespace(create=Mock(side_effect=sdk_error)))
    with pytest.raises(expected):
        OpenAIProvider(_settings(), client=client).generate_text(_request())


def test_refusal_and_malformed_output():
    refusal = SimpleNamespace(output=[SimpleNamespace(content=[SimpleNamespace(type="refusal")])])
    client = SimpleNamespace(responses=SimpleNamespace(parse=Mock(return_value=refusal)))
    with pytest.raises(AIRefusalError):
        OpenAIProvider(_settings(), client=client).generate_structured(_request(), StudyOSAIAnswer)
    client.responses.parse.return_value = SimpleNamespace(output=[], output_parsed=None)
    with pytest.raises(AIStructuredOutputError):
        OpenAIProvider(_settings(), client=client).generate_structured(_request(), StudyOSAIAnswer)
