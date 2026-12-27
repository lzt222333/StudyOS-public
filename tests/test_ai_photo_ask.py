"""临时图片问答的格式、会话、课程记忆和零写入测试。"""

import io
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import streamlit as st
from PIL import Image
from sqlalchemy import event, func, select
from streamlit.testing.v1 import AppTest

from studyos.ai.config import AISettings
from studyos.ai.deepseek_provider import DeepSeekProvider
from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.photo_ask import (
    PhotoImageContext, TooManyPhotoImagesError, add_photo_images,
    remove_photo_image, replace_photo_images,
)
from studyos.ai.types import StudyOSAIAnswer
from studyos.core.exceptions import AttachmentValidationError
from studyos.database.base import Base
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_attachment_service import ImageUpload
from studyos.services.problem_service import ProblemService


def _upload(format_name="PNG", color="red"):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format=format_name)
    suffix = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[format_name]
    mime = "image/jpeg" if format_name == "JPEG" else f"image/{suffix}"
    return ImageUpload(f"{color}.{suffix}", mime, buffer.getvalue())


def _services(factory):
    return (CourseService(factory), KnowledgePointService(factory),
            ProblemService(factory), MistakeService(factory))


def _page(*services):
    from studyos.ui.ai_page import render_ai_page
    render_ai_page(*services)


def _answer():
    return StudyOSAIAnswer(answer="这里先把独立源置零。", evidence_keys=[], limitations=[])


@pytest.mark.parametrize("format_name,mime", [
    ("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp"),
])
def test_photo_formats_use_verified_content(format_name, mime):
    upload = _upload(format_name)
    current = add_photo_images(PhotoImageContext(), [upload])
    assert len(current.images) == 1
    assert current.images[0].mime_type == mime
    assert current.images[0].data == upload.data


def test_invalid_oversize_count_remove_replace_and_deduplicate():
    initial = PhotoImageContext()
    with pytest.raises(AttachmentValidationError):
        add_photo_images(initial, [ImageUpload("伪装.png", "image/png", b"not image")])
    with pytest.raises(AttachmentValidationError):
        add_photo_images(initial, [ImageUpload("大.png", "image/png", b"x" * (15 * 1024 * 1024 + 1))])
    with pytest.raises(AttachmentValidationError):
        add_photo_images(initial, [ImageUpload("伪装.png", "image/png", _upload("JPEG").data)])
    uploads = [_upload("PNG", color) for color in ("red", "blue", "green", "yellow")]
    current = add_photo_images(initial, uploads)
    assert len(current.images) == 4
    assert add_photo_images(current, [uploads[0]]) is current
    with pytest.raises(TooManyPhotoImagesError, match="最多"):
        add_photo_images(current, [_upload("PNG", "black")])
    assert len(current.images) == 4
    removed = remove_photo_image(current, 1)
    assert len(removed.images) == 3 and removed.image_context_id != current.image_context_id
    replacement = replace_photo_images([_upload("WEBP", "purple")])
    assert len(replacement.images) == 1
    assert replacement.image_context_id != current.image_context_id


def test_camera_upload_reruns_and_clear_do_not_call_ai(session_factory, monkeypatch):
    files = {"camera": _upload("JPEG"), "uploads": []}

    def fake_camera(_label, **kwargs):
        if not kwargs["key"].endswith("_0"):
            return None
        item = files["camera"]
        return None if item is None else SimpleNamespace(
            name=item.filename, type=item.content_type, getvalue=lambda: item.data)

    def fake_uploader(_label, **kwargs):
        if not kwargs["key"].endswith("_0"):
            return []
        return [SimpleNamespace(name=item.filename, type=item.content_type,
                                getvalue=lambda item=item: item.data)
                for item in files["uploads"]]

    monkeypatch.setattr(st, "camera_input", fake_camera)
    monkeypatch.setattr(st, "file_uploader", fake_uploader)
    fake = FakeAIProvider(structured=_answer())
    app = AppTest.from_function(_page, args=_services(session_factory))
    app.session_state["ai_provider"] = fake
    app.run()
    first = app.session_state["ai_photo_context_global"]
    app.run()
    assert len(first.images) == 1
    assert app.session_state["ai_photo_context_global"].image_context_id == first.image_context_id
    files["uploads"] = [_upload("PNG", "blue")]
    app.run()
    assert len(app.session_state["ai_photo_context_global"].images) == 2
    app.run()
    assert len(app.session_state["ai_photo_context_global"].images) == 2
    assert fake.requests == []
    app.button(key="ai_photo_remove_global_0").click().run()
    assert len(app.session_state["ai_photo_context_global"].images) == 1
    app.button(key="ai_photo_clear_global").click().run()
    assert app.session_state["ai_photo_context_global"].images == ()
    assert not app.exception and fake.requests == []


@pytest.mark.parametrize("uploads,expected", [
    ([ImageUpload("坏.png", "image/png", b"invalid")], "不是有效图片"),
    ([_upload("PNG", color) for color in ("red", "blue", "green", "yellow", "black")],
     "一次最多向 AI 提供 4 张图片"),
])
def test_ui_rejects_invalid_or_fifth_image_in_chinese(
        session_factory, monkeypatch, uploads, expected):
    def fake_uploader(_label, **_kwargs):
        return [SimpleNamespace(name=item.filename, type=item.content_type,
                                getvalue=lambda item=item: item.data)
                for item in uploads]

    monkeypatch.setattr(st, "camera_input", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(st, "file_uploader", fake_uploader)
    fake = FakeAIProvider(structured=_answer())
    app = AppTest.from_function(_page, args=_services(session_factory))
    app.session_state["ai_provider"] = fake
    app.run()
    assert any(expected in item.value for item in app.error)
    assert app.session_state["ai_photo_context_global"].images == ()
    assert fake.requests == []


def test_course_photo_followup_memory_failure_recovery_and_no_writes(
        session_factory, database_engine, tmp_path):
    services = _services(session_factory)
    course = services[0].create_course("电路基础", language="ru")
    point = services[1].create_knowledge_point(course.id, "独立源置零")
    problem = services[2].create_problem(course.id, "旧题", knowledge_point_id=point.id)
    mistake = services[3].create_mistake(problem.id, my_answer="旧答案")
    memory = MemoryService(session_factory)
    memory.upsert_learner_profile(learning_preferences="先讲物理意义")
    memory.upsert_course_memory(course.id, recurring_confusions="电流源开路")
    memory.upsert_knowledge_point_memory(point.id, confusions="源置零")
    memory.create_learning_episode(course.id, "课堂讨论", "老师讲过叠加定理")
    with session_factory() as session:
        before = {name: session.scalar(select(func.count()).select_from(table))
                  for name, table in Base.metadata.tables.items()}
        before_fields = (session.get(type(point), point.id).mastery,
                         session.get(type(point), point.id).last_review,
                         session.get(type(mistake), mistake.id).review_count,
                         session.get(type(mistake), mistake.id).resolved)
    writes = []

    def watch_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
            writes.append(statement)

    event.listen(database_engine, "before_cursor_execute", watch_sql)
    fake = FakeAIProvider(structured=_answer(), error="timeout")
    app = AppTest.from_function(_page, args=services)
    app.session_state["ai_provider"] = fake
    app.session_state["ai_scope"] = f"course:{course.id}"
    photo = add_photo_images(PhotoImageContext(), [_upload("JPEG")])
    app.session_state[f"ai_photo_context_course:{course.id}"] = photo
    app.run()
    app.chat_input[0].set_value("这里为什么开路？")
    app.run()
    assert any("超时" in item.value for item in app.error)
    assert len(fake.requests) == 1
    assert app.session_state[f"ai_pending_question_course:{course.id}"] == "这里为什么开路？"
    assert app.session_state[f"ai_photo_context_course:{course.id}"].image_context_id == photo.image_context_id
    fake.error = None
    app.run()
    app.button(key=f"ai_retry_course:{course.id}").click().run()
    app.chat_input[0].set_value("还是没懂")
    app.run()
    assert len(fake.requests) == 3
    assert [request.prompt for request in fake.requests] == ["这里为什么开路？", "这里为什么开路？", "还是没懂"]
    for request in fake.requests:
        assert request.context.scope == f"course:{course.id}"
        assert len(request.context.images) == 1
        assert request.context.images[0].mime_type == "image/jpeg"
        assert request.context.images[0].data
        keys = {item.key for item in request.context.items}
        assert {"MEMORY:PROFILE", f"MEMORY:COURSE:{course.id}",
                f"MEMORY:KP:{point.id}", f"COURSE:{course.id}",
                f"KP:{point.id}"} <= keys
        assert any(key.startswith("EPISODE:") for key in keys)
        assert not any(key.startswith(("PROBLEM:", "MISTAKE:")) for key in keys)
    assert len(fake.requests[-1].history) == 2
    assert all(set(turn) == {"role", "content"} for turn in fake.requests[-1].history)
    app.button(key=f"ai_photo_clear_course:{course.id}").click().run()
    app.chat_input[0].set_value("继续解释")
    app.run()
    assert len(fake.requests[-1].context.images) == 0
    assert len(app.session_state[f"ai_history_course:{course.id}"]) == 6
    with session_factory() as session:
        after = {name: session.scalar(select(func.count()).select_from(table))
                 for name, table in Base.metadata.tables.items()}
        after_fields = (session.get(type(point), point.id).mastery,
                        session.get(type(point), point.id).last_review,
                        session.get(type(mistake), mistake.id).review_count,
                        session.get(type(mistake), mistake.id).resolved)
    assert before == after and before_fields == after_fields
    assert writes == []
    assert not (tmp_path / "attachments").exists()
    assert not app.exception


def test_global_photo_and_v4_pro_rejects_before_network(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    fake = FakeAIProvider(structured=_answer())
    app = AppTest.from_function(_page, args=services)
    app.session_state["ai_provider"] = fake
    app.session_state["ai_photo_context_global"] = add_photo_images(
        PhotoImageContext(), [_upload("PNG")])
    app.run()
    app.chat_input[0].set_value("这是什么？")
    app.run()
    assert len(fake.requests) == 1
    assert fake.requests[0].context.scope == "global"
    assert len(fake.requests[0].context.images) == 1
    assert f"COURSE:{course.id}" in {item.key for item in fake.requests[0].context.items}
    assert any("建议选择课程" in item.value for item in app.info)
    client = SimpleNamespace(responses=SimpleNamespace(create=Mock()))
    app.session_state["ai_provider"] = DeepSeekProvider(
        AISettings("deepseek", "test-only-key", "deepseek-v4-pro", 5), client=client)
    app.chat_input[0].set_value("再看这张图")
    app.run()
    assert any("不支持图片输入" in item.value for item in app.error)
    client.responses.create.assert_not_called()
    assert app.session_state["ai_pending_question_global"] == "再看这张图"
