"""只从进程环境读取 AI 配置，不保存密钥。"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AISettings:
    provider: str
    api_key: str | None
    model: str | None
    timeout_seconds: float
    reasoning_effort: str | None = None

    @property
    def ready(self) -> bool:
        return self.provider in {"openai", "deepseek"} and bool(self.api_key and self.model)

    @property
    def provider_label(self) -> str:
        return {"openai": "OpenAI", "deepseek": "DeepSeek"}.get(self.provider, self.provider)

    @property
    def credential_name(self) -> str:
        return {"openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}.get(
            self.provider, "API Key")

    @property
    def missing_key_message(self) -> str:
        return ("AI 尚未配置。" if self.provider == "openai"
                else f"{self.provider_label} API Key 尚未配置。")


def load_ai_settings() -> AISettings:
    """缺少配置时返回状态，而不阻止其他 StudyOS 页面运行。"""
    try:
        timeout = float(os.environ.get("STUDYOS_AI_TIMEOUT_SECONDS", "90"))
        if timeout <= 0:
            timeout = 90
    except ValueError:
        timeout = 90
    provider = os.environ.get("STUDYOS_AI_PROVIDER", "openai").strip().lower()
    credential_name = {"openai": "OPENAI_API_KEY", "deepseek": "DEEPSEEK_API_KEY"}.get(provider)
    api_key = (os.environ.get(credential_name) or None) if credential_name else None
    return AISettings(
        provider=provider,
        api_key=api_key,
        model=os.environ.get("STUDYOS_AI_MODEL") or None,
        timeout_seconds=timeout,
        reasoning_effort=os.environ.get("STUDYOS_AI_REASONING_EFFORT") or None,
    )
