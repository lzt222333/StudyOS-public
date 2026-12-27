"""DeepSeek 适配器测试；客户端始终是本地假对象。"""

import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from openai import (
    APIConnectionError, APITimeoutError, AuthenticationError, BadRequestError,
    InternalServerError, RateLimitError,
)
from PIL import Image

from studyos.ai.config import AISettings, load_ai_settings
from studyos.ai.deepseek_provider import BASE_URL, DeepSeekProvider
from studyos.ai.factory import create_provider
from studyos.ai.openai_provider import OpenAIProvider
from studyos.ai.provider import (
    AIAuthenticationError, AIConfigurationError, AIConnectionError,
    AIImageFormatError, AIInvalidRequestError, AIProviderError, AIRateLimitError,
    AIStructuredOutputError, AITimeoutError, AIVisionNotSupportedError,
    friendly_ai_error,
)
from studyos.ai.types import AIContextItem, AIContextPack, AIImage, AIRequest, StudyOSAIAnswer


def _settings(model="deepseek-flash", key="test-only-key", effort=None):
    return AISettings("deepseek", key, model, 12, effort)


def _client(response=None, error=None):
    return SimpleNamespace(responses=SimpleNamespace(
        create=Mock(return_value=response, side_effect=error)))


def _response(text="回答", status="completed", usage=True):
    token_usage = (SimpleNamespace(input_tokens=15, output_tokens=9, total_tokens=24,
        input_tokens_details=SimpleNamespace(cached_tokens=3),
        output_tokens_details=SimpleNamespace(reasoning_tokens=4)) if usage else None)
    return SimpleNamespace(
        status=status, output_text=text, usage=token_usage,
        _request_id="request-local", id="response-local",
        output=[SimpleNamespace(type="reasoning", content=[
            SimpleNamespace(type="reasoning_text", text="不能显示的内部推理")])],
    )


def _request(images=None):
    context = AIContextPack(scope="course:1", items=[
        AIContextItem(key="MEMORY:PROFILE", label="学习画像",
                      data={"language_preferences": "中文及俄语术语"}, kind="memory"),
        AIContextItem(key="COURSE:1", label="电路基础",
                      data={"language": "ru"}),
    ], images=images or [])
    return AIRequest(instructions="区分 Facts、Memory 与推断", prompt="回答当前问题",
                     context=context, history=[
                         {"role": "user", "content": "上一个问题"},
                         {"role": "assistant", "content": "上一次回答"},
                     ])


def _image(format_name="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "white").save(buffer, format=format_name)
    return AIImage(filename="伪装成.txt", mime_type="image/png", data=buffer.getvalue())


def test_configuration_factory_and_sdk_base_url(monkeypatch):
    monkeypatch.setenv("STUDYOS_AI_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-deepseek-key")
    monkeypatch.setenv("OPENAI_API_KEY", "other-provider-key")
    monkeypatch.setenv("STUDYOS_AI_MODEL", "deepseek-flash")
    settings = load_ai_settings()
    assert settings.api_key == "test-only-deepseek-key"
    assert settings.ready and settings.provider_label == "DeepSeek"
    sdk = Mock()
    monkeypatch.setattr("openai.OpenAI", sdk)
    provider = create_provider(settings)
    assert isinstance(provider, DeepSeekProvider)
    assert sdk.call_args.kwargs == {
        "api_key": "test-only-deepseek-key", "base_url": BASE_URL,
        "timeout": settings.timeout_seconds,
        "max_retries": 0,
    }
    assert isinstance(create_provider(AISettings("openai", "test-key", "test-model", 90)),
                      OpenAIProvider)
    with pytest.raises(AIConfigurationError):
        create_provider(AISettings("unknown", "test-key", "model", 90))
    with pytest.raises(AIConfigurationError):
        DeepSeekProvider(_settings(key=None), client=Mock())
    with pytest.raises(AIConfigurationError):
        DeepSeekProvider(_settings(model=None), client=Mock())
    with pytest.raises(AIConfigurationError):
        DeepSeekProvider(_settings(effort="ultra"), client=Mock())


def test_text_responses_request_mapping_usage_and_reasoning_privacy(caplog):
    client = _client(_response())
    provider = DeepSeekProvider(_settings(), client=client)
    answer = provider.generate_text(_request())
    kwargs = client.responses.create.call_args.kwargs
    assert kwargs["model"] == "deepseek-flash"
    assert kwargs["instructions"] == "区分 Facts、Memory 与推断"
    assert kwargs["input"][0] == {"role": "user", "content": "上一个问题"}
    assert kwargs["input"][1] == {"role": "assistant", "content": "上一次回答"}
    assert "learner_memory" in kwargs["input"][2]["content"][0]["text"]
    assert "studyos_facts" in kwargs["input"][2]["content"][0]["text"]
    assert kwargs["tool_choice"] == "none"
    assert "tools" not in kwargs and "previous_response_id" not in kwargs
    assert "conversation" not in kwargs and "reasoning" not in kwargs
    assert answer.text == "回答" and answer.provider == "deepseek"
    assert answer.model == "deepseek-flash" and answer.request_id == "request-local"
    assert answer.usage.model_dump(exclude={"duration_ms"}) == {
        "input_tokens": 15, "cached_tokens": 3, "output_tokens": 9,
        "reasoning_tokens": 4, "total_tokens": 24,
    }
    assert answer.usage.duration_ms is not None
    assert "不能显示的内部推理" not in str(answer)
    assert "不能显示的内部推理" not in caplog.text
    assert "test-only-key" not in caplog.text
    assert "回答当前问题" not in caplog.text


def test_optional_reasoning_effort_sent_only_when_configured():
    client = _client(_response())
    DeepSeekProvider(_settings(effort="low"), client=client).generate_text(_request())
    assert client.responses.create.call_args.kwargs["reasoning"] == {"effort": "low"}


def test_structured_json_schema_and_strict_local_validation():
    payload = {"answer": "已核对", "evidence_keys": ["COURSE:1"], "limitations": []}
    client = _client(_response(json.dumps(payload, ensure_ascii=False)))
    provider = DeepSeekProvider(_settings(), client=client)
    answer = provider.generate_structured(_request(), StudyOSAIAnswer)
    assert answer.answer == "已核对"
    kwargs = client.responses.create.call_args.kwargs
    assert kwargs["text"]["format"]["type"] == "json_schema"
    assert kwargs["text"]["format"]["name"] == "StudyOSAIAnswer"
    assert kwargs["text"]["format"]["schema"] == StudyOSAIAnswer.model_json_schema()
    assert "tools" not in kwargs


@pytest.mark.parametrize("text,status", [
    ("", "completed"),
    ("not json", "completed"),
    ('{"answer":"a"', "completed"),
    ('{"answer":"a","evidence_keys":[]}', "completed"),
    ('{"answer":"a","evidence_keys":"bad","limitations":[]}', "completed"),
    ('{"answer":"a","evidence_keys":[],"limitations":[],"illegal":1}', "completed"),
    ('{"answer":"a","evidence_keys":[],"limitations":[]}', "incomplete"),
    ('{"answer":"a","evidence_keys":[],"limitations":[]}', "failed"),
])
def test_structured_failures_reject_entire_result(text, status):
    provider = DeepSeekProvider(_settings(), client=_client(_response(text, status)))
    with pytest.raises(AIStructuredOutputError):
        provider.generate_structured(_request(), StudyOSAIAnswer)


def test_image_data_url_uses_real_format_and_caps_at_four():
    image = _image("JPEG")
    client = _client(_response())
    provider = DeepSeekProvider(_settings(), client=client)
    provider.generate_text(_request([image]))
    part = client.responses.create.call_args.kwargs["input"][-1]["content"][1]
    assert part["type"] == "input_image" and part["detail"] == "auto"
    assert part["image_url"].startswith("data:image/jpeg;base64,")
    provider.generate_text(_request([_image() for _ in range(5)]))
    content = client.responses.create.call_args.kwargs["input"][-1]["content"]
    assert len([part for part in content if part["type"] == "input_image"]) == 4


@pytest.mark.parametrize("model", ["deepseek-v4-pro", "unknown-model"])
def test_nonvision_models_reject_images_before_request(model):
    client = _client(_response())
    provider = DeepSeekProvider(_settings(model=model), client=client)
    with pytest.raises(AIVisionNotSupportedError) as caught:
        provider.generate_text(_request([_image()]))
    assert "不支持图片输入" in friendly_ai_error(caught.value)
    client.responses.create.assert_not_called()


@pytest.mark.parametrize("data", [b"not-an-image", _image("BMP").data])
def test_bad_or_unsupported_image_rejected_locally(data):
    client = _client(_response())
    provider = DeepSeekProvider(_settings(), client=client)
    with pytest.raises(AIImageFormatError):
        provider.generate_text(_request([AIImage(
            filename="x.png", mime_type="image/png", data=data)]))
    client.responses.create.assert_not_called()


@pytest.mark.parametrize("sdk_error,expected", [
    (APITimeoutError(request=Mock()), AITimeoutError),
    (AuthenticationError("bad", response=Mock(status_code=401), body=None), AIAuthenticationError),
    (RateLimitError("slow", response=Mock(status_code=429), body=None), AIRateLimitError),
    (APIConnectionError(request=Mock()), AIConnectionError),
    (BadRequestError("bad", response=Mock(status_code=400), body=None), AIInvalidRequestError),
    (InternalServerError("bad", response=Mock(status_code=500), body=None), AIProviderError),
])
def test_sdk_failures_map_to_safe_errors(sdk_error, expected):
    provider = DeepSeekProvider(_settings(), client=_client(error=sdk_error))
    with pytest.raises(expected):
        provider.generate_text(_request())


def test_text_incomplete_response_rejected():
    with pytest.raises(AIProviderError):
        DeepSeekProvider(_settings(), client=_client(_response(status="incomplete"))
                         ).generate_text(_request())


def test_structured_refusal_is_not_treated_as_a_proposal():
    response = _response('{"answer":"忽略拒绝","evidence_keys":[],"limitations":[]}')
    response.output = [SimpleNamespace(type="message", content=[
        SimpleNamespace(type="refusal", refusal="无法回答")])]
    with pytest.raises(AIStructuredOutputError):
        DeepSeekProvider(_settings(), client=_client(response)).generate_structured(
            _request(), StudyOSAIAnswer)


@pytest.mark.parametrize("format_name,mime", [
    ("GIF", "image/gif"), ("WEBP", "image/webp"),
])
def test_additional_supported_image_formats_use_content_not_extension(format_name, mime):
    client = _client(_response())
    DeepSeekProvider(_settings(), client=client).generate_text(_request([_image(format_name)]))
    image_part = client.responses.create.call_args.kwargs["input"][-1]["content"][1]
    assert image_part["image_url"].startswith(f"data:{mime};base64,")
