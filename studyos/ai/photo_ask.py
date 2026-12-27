"""会话内图片上下文；不访问数据库和文件系统。"""

from dataclasses import dataclass, field
from hashlib import sha256
from uuid import uuid4

from studyos.ai.types import AIImage
from studyos.services.problem_attachment_service import ImageUpload, validate_image_upload


MAX_PHOTO_IMAGES = 4


class TooManyPhotoImagesError(ValueError):
    """单次 AI 图片超过上限。"""


@dataclass(frozen=True)
class PhotoImageContext:
    image_context_id: str = field(default_factory=lambda: uuid4().hex)
    images: tuple[AIImage, ...] = ()


def image_fingerprint(data: bytes) -> str:
    """按内容识别相机重跑和相册重复选择。"""
    return sha256(data).hexdigest()


def add_photo_images(current: PhotoImageContext,
                     uploads: list[ImageUpload]) -> PhotoImageContext:
    """整批验证并加入不重复图片；失败时保留原图片组。"""
    known = {image_fingerprint(image.data) for image in current.images}
    additions: list[AIImage] = []
    for upload in uploads:
        digest = image_fingerprint(upload.data)
        if digest in known:
            continue
        _, mime = validate_image_upload(upload)
        additions.append(AIImage(filename=upload.filename or "photo.jpg",
                                 mime_type=mime, data=upload.data))
        known.add(digest)
    if len(current.images) + len(additions) > MAX_PHOTO_IMAGES:
        raise TooManyPhotoImagesError("一次最多向 AI 提供 4 张图片。")
    if not additions:
        return current
    return PhotoImageContext(images=(*current.images, *additions))


def remove_photo_image(current: PhotoImageContext, index: int) -> PhotoImageContext:
    """删除单张后给余下图片建立新的视觉上下文 ID。"""
    if not 0 <= index < len(current.images):
        raise IndexError(index)
    return PhotoImageContext(images=current.images[:index] + current.images[index + 1:])


def replace_photo_images(uploads: list[ImageUpload]) -> PhotoImageContext:
    """替换整组图片，保留外层文字聊天。"""
    return add_photo_images(PhotoImageContext(), uploads)
