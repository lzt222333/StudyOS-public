"""题目附件的格式、安全、顺序和删除回归测试。"""

import io
import re
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from studyos.core.config import AttachmentSettings
from studyos.core.exceptions import ProblemHasDependenciesError, ProblemNotFoundError, ValidationError
from studyos.database.models import ProblemAttachment
from studyos.services.course_service import CourseService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService
from studyos.services.problem_capture_service import ProblemCaptureService
from studyos.services.problem_service import ProblemService
from studyos.storage.attachment_storage import AttachmentStorage


def upload(format_name: str = "PNG", filename: str | None = None,
           mime: str | None = None) -> ImageUpload:
    """生成真实的小图片，而不是伪造文件头。"""

    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, format=format_name)
    extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[format_name]
    return ImageUpload(filename or f"截图.{extension}", mime or f"image/{'jpeg' if format_name == 'JPEG' else extension}", buffer.getvalue())


@pytest.fixture
def attachment_services(session_factory, tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    settings = AttachmentSettings(max_image_mb=1, max_images_per_problem=3)
    problems = ProblemService(session_factory, storage)
    attachments = ProblemAttachmentService(session_factory, storage, settings)
    course = CourseService(session_factory).create_course("电路基础")
    problem = problems.create_problem(course.id, "原题")
    return problems, attachments, storage, course, problem


@pytest.mark.parametrize("format_name", ["PNG", "JPEG", "WEBP"])
def test_single_image_original_bytes_and_safe_path(attachment_services, format_name):
    _, service, storage, _, problem = attachment_services
    original = upload(format_name, "../../evil." + {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[format_name])
    item = service.add_images(problem.id, [original])[0]
    assert item.original_filename == original.filename
    assert item.file_size == len(original.data)
    assert re.fullmatch(r"problems/[0-9a-f]{32}\.(png|jpg|webp)", item.file_path)
    assert storage.resolve(item.file_path).read_bytes() == original.data
    assert storage.resolve(item.file_path).is_relative_to(storage.root)
    assert not (storage.root.parent / "evil.png").exists()


def test_multiple_images_order_and_existing_problem(attachment_services):
    problems, service, storage, _, problem = attachment_services
    first = service.add_images(problem.id, [upload("PNG", "一.png"), upload("JPEG", "二.jpg")])
    second = service.add_images(problem.id, [upload("WEBP", "三.webp")])
    assert [item.sort_order for item in first + second] == [0, 1, 2]
    assert [item.original_filename for item in problems.get_problem(problem.id).attachments] == ["一.png", "二.jpg", "三.webp"]
    assert len(service.list_attachments(problem.id)) == 3
    assert len(storage.find_orphan_attachment_files({item.file_path for item in first + second})) == 0


@pytest.mark.parametrize("bad", [
    ImageUpload("假.png", "image/png", b"not an image"),
    ImageUpload("空.png", "image/png", b""),
    ImageUpload("错.pdf", "application/pdf", b"not an image"),
    ImageUpload("错.png", "text/plain", upload().data),
    ImageUpload("错.jpg", "image/jpeg", upload().data),
])
def test_invalid_image_rejects_entire_batch(attachment_services, bad):
    _, service, storage, _, problem = attachment_services
    with pytest.raises(ValidationError, match=bad.filename):
        service.add_images(problem.id, [upload(), bad])
    assert service.list_attachments(problem.id) == []
    assert list((storage.root / "problems").glob("*")) == [] if (storage.root / "problems").exists() else True


def test_size_count_missing_problem_and_path_traversal(attachment_services):
    _, service, storage, _, problem = attachment_services
    with pytest.raises(ValidationError, match="超过"):
        service.add_images(problem.id, [ImageUpload("大.png", "image/png", b"x" * (1024 * 1024 + 1))])
    with pytest.raises(ProblemNotFoundError):
        service.add_images(9999, [upload()])
    service.add_images(problem.id, [upload(), upload(), upload()])
    with pytest.raises(ValidationError, match="最多"):
        service.add_images(problem.id, [upload()])
    with pytest.raises(ValidationError):
        storage.resolve("../evil.png")
    with pytest.raises(ValidationError):
        storage.resolve("problems/../../evil.png")


def test_delete_attachment_missing_file_and_problem_cascade(attachment_services, session_factory):
    problems, service, storage, _, problem = attachment_services
    first, second = service.add_images(problem.id, [upload(), upload()])
    storage.delete(first.file_path)
    assert service.delete_attachment(first.id)
    assert len(service.list_attachments(problem.id)) == 1
    assert not service.delete_attachment(first.id)
    second_path = storage.resolve(second.file_path)
    assert problems.delete_problem(problem.id)
    assert not second_path.exists()
    with session_factory() as session:
        assert session.scalars(select(ProblemAttachment)).all() == []


def test_mistake_restrict_preserves_problem_and_images(attachment_services, session_factory):
    problems, service, storage, _, problem = attachment_services
    item = service.add_images(problem.id, [upload()])[0]
    mistake = MistakeService(session_factory).create_mistake(problem.id)
    assert len(MistakeService(session_factory).get_mistake(mistake.id).problem.attachments) == 1
    with pytest.raises(ProblemHasDependenciesError):
        problems.delete_problem(problem.id)
    assert problems.get_problem(problem.id) is not None
    assert storage.resolve(item.file_path).exists()
    assert len(service.list_attachments(problem.id)) == 1


def test_failed_commit_removes_new_files(attachment_services, session_factory):
    _, service, storage, _, problem = attachment_services

    def fail_commit(session):
        raise RuntimeError("模拟提交失败")

    event.listen(Session, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="模拟提交失败"):
            service.add_images(problem.id, [upload(), upload()])
    finally:
        event.remove(Session, "before_commit", fail_commit)
    assert service.list_attachments(problem.id) == []
    assert list((storage.root / "problems").iterdir()) == []


def test_capture_image_only_text_and_failure_cleanup(attachment_services):
    problems, attachments, storage, course, _ = attachment_services
    capture = ProblemCaptureService(problems, attachments)
    image_problem = capture.capture(course_id=course.id, question="", uploads=[upload("PNG", "Screenshot_01.png")])
    assert image_problem.question == "图片题目 · Screenshot_01"
    assert len(image_problem.attachments) == 1
    text_problem = capture.capture(course_id=course.id, question="文字", uploads=[upload()])
    assert text_problem.question == "文字" and len(text_problem.attachments) == 1
    plain_problem = capture.capture(course_id=course.id, question="纯文字", uploads=[])
    assert plain_problem.attachments == []
    before = len(problems.list_problems())
    with pytest.raises(ValidationError, match="有效"):
        capture.capture(course_id=course.id, question="", uploads=[ImageUpload("坏.png", "image/png", b"bad")])
    assert len(problems.list_problems()) == before
    assert len(list((storage.root / "problems").iterdir())) == 2
    with pytest.raises(ValidationError, match="请输入"):
        capture.capture(course_id=course.id, question="", uploads=[])


def test_capture_without_filename_uses_timestamp(attachment_services):
    problems, attachments, _, course, _ = attachment_services
    source = upload()
    problem = ProblemCaptureService(problems, attachments).capture(
        course_id=course.id, question="",
        uploads=[ImageUpload("", "image/png", source.data)],
    )
    assert re.fullmatch(r"图片题目 · \d{8}-\d{6}", problem.question)
    assert problem.attachments[0].original_filename == "未命名图片"
