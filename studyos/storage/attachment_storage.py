"""题目图片的路径、读写与清理。"""

import hashlib
import logging
from functools import wraps
from pathlib import Path, PurePosixPath
from uuid import uuid4

from studyos.core.config import get_attachment_path
from studyos.core.exceptions import ValidationError


def _hide_digest_path(operation):
    """Keep OS filenames out of tracebacks for digest-tagged conversation files."""
    @wraps(operation)
    def protected(self, relative_path, *args, **kwargs):
        try:
            return operation(self, relative_path, *args, **kwargs)
        except OSError as error:
            if error.filename is None or ".sha256-" not in relative_path:
                raise
            raise type(error)(error.errno, "Conversation attachment I/O failed") from None

    return protected


class AttachmentStorage:
    """只允许操作附件根目录中由系统生成的题目图片。"""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or get_attachment_path()).expanduser().resolve()

    def new_path(self, extension: str) -> str:
        """返回相对于附件根目录的 UUID 路径。"""

        if extension not in {"png", "jpg", "webp"}:
            raise ValidationError("不支持的图片格式。")
        return f"problems/{uuid4().hex}.{extension}"

    def new_conversation_path(self, extension: str, data: bytes | None = None) -> str:
        """为聊天原图生成独立的随机路径。"""
        if extension not in {"png", "jpg", "webp"}:
            raise ValidationError("不支持的图片格式。")
        # The database already stores this private path. Legacy UUIDs stay unchanged.
        name = uuid4().hex
        if data is not None:
            name += ".sha256-" + hashlib.sha256(data).hexdigest()
        return f"conversations/{name}.{extension}"

    def read_conversation(self, relative_path: str, size: int) -> bytes:
        try:
            path = self.resolve(relative_path)
            if size <= 0 or path.stat().st_size != size:
                raise ValidationError("无法核对原图。")
            with path.open("rb") as stream:
                data = stream.read(size + 1)
        except OSError:
            raise ValidationError("无法核对原图。") from None
        _, tagged, expected = PurePosixPath(relative_path).stem.partition(".sha256-")
        if len(data) != size or (tagged and hashlib.sha256(data).hexdigest() != expected):
            raise ValidationError("无法核对原图。")
        return data

    def resolve(self, relative_path: str) -> Path:
        """拒绝绝对路径、路径穿越和非题目目录。"""

        path = PurePosixPath(relative_path)
        if (
            path.is_absolute()
            or len(path.parts) != 2
            or path.parts[0] not in {"problems", "conversations"}
            or path.parts[1] in {".", ".."}
            or "\\" in relative_path
        ):
            raise ValidationError("附件路径无效。")
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root):
            raise ValidationError("附件路径越界。")
        return target

    @_hide_digest_path
    def write(self, relative_path: str, data: bytes) -> None:
        """原样写入图片字节；排除重名覆盖。"""

        path = self.resolve(relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Only clean up after exclusive creation succeeds. A collision belongs to someone else.
        stream = path.open("xb")
        try:
            with stream:
                if stream.write(data) != len(data):
                    raise OSError("Incomplete attachment write")
        except Exception:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).warning("Incomplete attachment cleanup failed")
            raise

    @_hide_digest_path
    def delete(self, relative_path: str) -> bool:
        """删除附件文件；返回文件原本是否存在。"""

        path = self.resolve(relative_path)
        existed = path.exists()
        path.unlink(missing_ok=True)
        return existed

    def find_orphan_attachment_files(self, referenced_paths: set[str]) -> list[Path]:
        """只列出未知文件，不自动删除。"""

        folder = self.root / "problems"
        if not folder.exists():
            return []
        return sorted(
            path for path in folder.iterdir()
            if path.is_file() and path.relative_to(self.root).as_posix() not in referenced_paths
        )
