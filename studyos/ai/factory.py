"""集中选择已配置的 AI Provider。"""

from studyos.ai.config import AISettings, load_ai_settings
from studyos.ai.deepseek_provider import DeepSeekProvider
from studyos.ai.openai_provider import OpenAIProvider
from studyos.ai.provider import AIConfigurationError, AIProvider


def create_provider(settings: AISettings | None = None) -> AIProvider | None:
    """配置不完整时返回空；未知 Provider 明确报错。"""
    settings = settings or load_ai_settings()
    providers = {"openai": OpenAIProvider, "deepseek": DeepSeekProvider}
    provider_class = providers.get(settings.provider)
    if provider_class is None:
        raise AIConfigurationError("Unknown AI provider")
    if not settings.ready:
        return None
    return provider_class(settings)
