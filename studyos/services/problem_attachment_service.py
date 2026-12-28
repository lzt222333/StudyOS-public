"""题目原图校验、批量添加和删除。"""

import io
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from studyos.core.config import AttachmentSettings, load_settings
from studyos.core.exceptions import AttachmentValidationError, ProblemNotFoundError, ValidationError
from studyos.database.models import Problem, ProblemAttachment
from studyos.database.session import SessionLocal
from studyos.storage.attachment_storage import AttachmentStorage


LOGGER = logging.getLogger(__name__)
FORMAT_INFO = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "WEBP": ("webp", "image/webp"),
}
EXTENSIONS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP"}


@dataclass(frozen=True)
class ImageUpload:
    """与 Streamlit 无关的图片上传数据。"""

    filename: str
    content_type: str | None
    data: bytes


def validate_image_upload(upload: ImageUpload,
                          settings: AttachmentSettings | None = None, *,
                          display_name: str | None = None) -> tuple[str, str]:
    """纯内存验证图片，可供正式附件和临时 AI 输入共用。"""
    settings = settings or load_settings().attachments
    name = display_name or upload.filename or "未命名文件"
    if not isinstance(upload.data, bytes) or not upload.data:
        raise AttachmentValidationError(f"{name}：图片为空。")
    if len(upload.data) > settings.max_image_mb * 1024 * 1024:
        raise AttachmentValidationError(f"{name}：图片超过 {settings.max_image_mb} MB。")
    suffix = upload.filename.rsplit(".", 1)[-1].lower() if "." in (upload.filename or "") else ""
    expected = EXTENSIONS.get(suffix)
    if upload.filename and expected is None:
        raise AttachmentValidationError(f"{name}：只支持 PNG、JPEG 和 WEBP。")
    try:
        with Image.open(io.BytesIO(upload.data)) as image:
            actual = image.format
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise AttachmentValidationError(f"{name}：文件不是有效图片。") from error
    if actual not in FORMAT_INFO:
        raise AttachmentValidationError(f"{name}：只支持 PNG、JPEG 和 WEBP。")
    if expected is not None and actual != expected:
        raise AttachmentValidationError(f"{name}：文件扩展名与图片内容不符。")
    extension, mime = FORMAT_INFO[actual]
    if upload.content_type and upload.content_type.lower() not in {
            mime, "image/jpg" if actual == "JPEG" else mime}:
        raise AttachmentValidationError(f"{name}：文件类型与图片内容不符。")
    return extension, mime


class ProblemAttachmentService:
    """管理一个题目的多张原始图片。"""

    def __init__(
        self,
        session_factory: Callable[[], Session] = SessionLocal,
        storage: AttachmentStorage | None = None,
        settings: AttachmentSettings | None = None,
    ) -> None:
        self._session_factory = session_factory
        self.storage = storage or AttachmentStorage()
        self.settings = settings or load_settings().attachments

    def _validate(self, upload: ImageUpload) -> tuple[str, str]:
        """检查大小、扩展名、MIME 与真实图片内容。"""
        return validate_image_upload(upload, self.settings)

    def add_images(self, problem_id: int, uploads: Sequence[ImageUpload]) -> list[ProblemAttachment]:
        """先整批验证，再写文件和提交元数据；失败时清理本批文件。"""

        with self._session_factory() as session:
            if session.get(Problem, problem_id) is None:
                raise ProblemNotFoundError(problem_id)
            if not uploads:
                return []
            validated = [self._validate(upload) for upload in uploads]
            existing = session.scalar(
                select(func.count()).select_from(ProblemAttachment)
                .where(ProblemAttachment.problem_id == problem_id)
            ) or 0
            if existing + len(uploads) > self.settings.max_images_per_problem:
                raise AttachmentValidationError(f"每道题最多 {self.settings.max_images_per_problem} 张图片。")
            max_order = session.scalar(
                select(func.max(ProblemAttachment.sort_order))
                .where(ProblemAttachment.problem_id == problem_id)
            )
            next_order = 0 if max_order is None else max_order + 1
            written: list[str] = []
            created: list[ProblemAttachment] = []
            try:
                for index, (upload, (extension, mime)) in enumerate(zip(uploads, validated)):
                    relative_path = self.storage.new_path(extension)
                    self.storage.write(relative_path, upload.data)
                    written.append(relative_path)
                    attachment = ProblemAttachment(
                        problem_id=problem_id,
                        file_path=relative_path,
                        original_filename=upload.filename or "未命名图片",
                        mime_type=mime,
                        file_size=len(upload.data),
                        sort_order=next_order + index,
                    )
                    session.add(attachment)
                    created.append(attachment)
                session.commit()
            except Exception:
                session.rollback()
                for path in written:
                    try:
                        self.storage.delete(path)
                    except OSError:
                        LOGGER.warning("清理失败的上传文件失败：%s", path, exc_info=True)
                raise
            return created

    def list_attachments(self, problem_id: int) -> list[ProblemAttachment]:
        """按稳定顺序返回附件元数据。"""

        with self._session_factory() as session:
            if session.get(Problem, problem_id) is None:
                raise ProblemNotFoundError(problem_id)
            return list(session.scalars(
                select(ProblemAttachment)
                .where(ProblemAttachment.problem_id == problem_id)
                .order_by(ProblemAttachment.sort_order, ProblemAttachment.id)
            ).all())

    def delete_attachment(self, attachment_id: int) -> bool:
        """先提交元数据删除，再清理磁盘文件。"""

        with self._session_factory() as session:
            attachment = session.get(ProblemAttachment, attachment_id)
            if attachment is None:
                return False
            path = attachment.file_path
            try:
                session.delete(attachment)
                session.commit()
            except Exception:
                session.rollback()
                raise
        try:
            if not self.storage.delete(path):
                LOGGER.warning("附件记录已删除，磁盘文件原本不存在：%s", path)
        except (OSError, ValidationError):
            LOGGER.warning("附件记录已删除，磁盘文件清理失败：%s", path, exc_info=True)
        return True
