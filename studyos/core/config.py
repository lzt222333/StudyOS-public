"""StudyOS 配置加载与路径解析。"""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"


class DatabaseSettings(BaseModel):
    """数据库配置。"""

    model_config = ConfigDict(frozen=True)

    path: Path = Field(default=Path("data/studyos.db"))


class AppSettings(BaseModel):
    """应用配置。"""

    model_config = ConfigDict(frozen=True)

    name: str = "StudyOS"


class AttachmentSettings(BaseModel):
    """本机图片存储和上传限制。"""

    model_config = ConfigDict(frozen=True)

    path: Path = Path("data/attachments")
    max_image_mb: int = Field(default=15, gt=0)
    max_images_per_problem: int = Field(default=10, gt=0)


class Settings(BaseModel):
    """StudyOS 完整配置。"""

    model_config = ConfigDict(frozen=True)

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    app: AppSettings = Field(default_factory=AppSettings)
    attachments: AttachmentSettings = Field(default_factory=AttachmentSettings)


def load_settings(settings_path: Path | None = None) -> Settings:
    """从 YAML 文件读取并验证配置。"""

    path = (settings_path or DEFAULT_SETTINGS_PATH).resolve()
    with path.open("r", encoding="utf-8") as file:
        raw_settings: dict[str, Any] = yaml.safe_load(file) or {}
    return Settings.model_validate(raw_settings)


def get_database_path(settings: Settings | None = None) -> Path:
    """返回基于项目根目录解析后的数据库绝对路径。"""

    configured_path = (settings or load_settings()).database.path.expanduser()
    if not configured_path.is_absolute():
        configured_path = PROJECT_ROOT / configured_path
    return configured_path.resolve()


def get_attachment_path(settings: Settings | None = None) -> Path:
    """返回不依赖启动目录的附件根路径。"""

    configured_path = (settings or load_settings()).attachments.path.expanduser()
    if not configured_path.is_absolute():
        configured_path = PROJECT_ROOT / configured_path
    return configured_path.resolve()
