"""AI 上下文只读、隔离、预算和附件测试。"""

from io import BytesIO

import pytest
from PIL import Image

from studyos.ai.context import ContextBuilder
from studyos.core.exceptions import CourseNotFoundError, MistakeNotFoundError, ProblemNotFoundError
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService
from studyos.services.problem_service import ProblemService
from studyos.storage.attachment_storage import AttachmentStorage


def _services(session_factory, tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    courses = CourseService(session_factory)
    points = KnowledgePointService(session_factory)
    problems = ProblemService(session_factory, storage)
    mistakes = MistakeService(session_factory)
    return courses, points, problems, mistakes, storage


def test_context_scopes_and_course_isolation(session_factory, tmp_path):
    courses, points, problems, mistakes, _ = _services(session_factory, tmp_path)
    first = courses.create_course("电路基础")
    second = courses.create_course("概率论")
    point = points.create_knowledge_point(first.id, "叠加定理")
    problem = problems.create_problem(first.id, "叠加定理如何使用？", knowledge_point_id=point.id)
    other = problems.create_problem(second.id, "计算概率")
    mistake = mistakes.create_mistake(problem.id, my_answer="错解")
    builder = ContextBuilder(courses, points, problems, mistakes)

    global_pack = builder.build_global_context()
    course_pack = builder.build_course_context(first.id)
    problem_pack = builder.build_problem_context(problem.id)
    mistake_pack = builder.build_mistake_context(mistake.id)

    assert {f"COURSE:{first.id}", f"COURSE:{second.id}"} <= {i.key for i in global_pack.items}
    assert f"PROBLEM:{problem.id}" in {i.key for i in course_pack.items}
    assert f"PROBLEM:{other.id}" not in {i.key for i in course_pack.items}
    assert f"KP:{point.id}" in {i.key for i in problem_pack.items}
    assert f"MISTAKE:{mistake.id}" in {i.key for i in mistake_pack.items}
    assert mistake_pack.evidence(["KP:999", f"MISTAKE:{mistake.id}"])[0].key == f"MISTAKE:{mistake.id}"
    assert len(mistake_pack.evidence(["KP:999", f"MISTAKE:{mistake.id}"])) == 1
    with pytest.raises(CourseNotFoundError):
        builder.build_course_context(9999)
    with pytest.raises(ProblemNotFoundError):
        builder.build_problem_context(9999)
    with pytest.raises(MistakeNotFoundError):
        builder.build_mistake_context(9999)


def test_context_budget_and_truncated(session_factory, tmp_path, monkeypatch):
    from studyos.ai import context as module

    courses, points, problems, mistakes, _ = _services(session_factory, tmp_path)
    course = courses.create_course("电路基础")
    for index in range(3):
        points.create_knowledge_point(course.id, f"知识点{index}")
        problem = problems.create_problem(course.id, f"题目{index}")
        mistakes.create_mistake(problem.id)
    monkeypatch.setattr(module, "COURSE_POINTS_LIMIT", 2)
    monkeypatch.setattr(module, "COURSE_PROBLEMS_LIMIT", 2)
    monkeypatch.setattr(module, "COURSE_MISTAKES_LIMIT", 2)
    monkeypatch.setattr(module, "GLOBAL_RECENT_LIMIT", 2)
    builder = ContextBuilder(courses, points, problems, mistakes)
    course_pack = builder.build_course_context(course.id)
    global_pack = builder.build_global_context()
    assert course_pack.truncated and global_pack.truncated
    assert sum(item.key.startswith("KP:") for item in course_pack.items) == 2
    assert sum(item.key.startswith("PROBLEM:") for item in global_pack.items) == 2


def test_image_context_reads_only_first_four_originals(session_factory, tmp_path):
    courses, points, problems, mistakes, storage = _services(session_factory, tmp_path)
    course = courses.create_course("电路基础")
    problem = problems.create_problem(course.id, "图片题")
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    original = buffer.getvalue()
    attachments = ProblemAttachmentService(session_factory, storage)
    attachments.add_images(problem.id, [ImageUpload(f"{index}.png", "image/png", original)
                                        for index in range(5)])
    builder = ContextBuilder(courses, points, problems, mistakes)
    pack = builder.build_problem_context(problem.id)
    assert pack.attachment_count == 5
    assert len(pack.images) == 4
    assert pack.truncated
    assert all(image.data == original for image in pack.images)
    assert len(builder.build_mistake_context(mistakes.create_mistake(problem.id).id).images) == 4
    for attachment in attachments.list_attachments(problem.id):
        assert storage.resolve(attachment.file_path).read_bytes() == original
