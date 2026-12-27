"""临时数据库与假 AI 下验证课堂页面的完整交互。"""

from base64 import b64decode
from hashlib import sha256

from streamlit.testing.v1 import AppTest

from studyos.ai.classroom_types import ClassSessionSummary, MemoryCandidate
from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.photo_ask import PhotoImageContext
from studyos.ai.types import AIImage, StudyOSAIAnswer
from studyos.services.classroom_session_service import ClassroomSessionService
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.memory_service import MemoryService
from studyos.services.problem_service import ProblemService
from tests.test_problem_ui import main_test_app


def _services(session_factory):
    return (CourseService(session_factory), KnowledgePointService(session_factory),
            ProblemService(session_factory), MistakeService(session_factory))


def _app(services, fake=None):
    app = AppTest.from_function(main_test_app, args=services)
    if fake is not None:
        app.session_state["ai_provider"] = fake
    return app.run()


def test_classroom_refresh_question_photo_creation_and_summary(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    other = services[0].create_course("概率论")
    classroom = ClassroomSessionService(session_factory)
    fake = FakeAIProvider(structured=StudyOSAIAnswer(
        answer="先断开电流源。", evidence_keys=[], limitations=[]))
    app = _app(services, fake)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.button(key=f"classroom_start_{course.id}").click().run()
    started = classroom.get_active_session()
    assert started is not None and started.course_id == course.id

    # 新浏览器会话不带 Streamlit 状态，课堂仍从数据库恢复。
    restored = _app(services, fake)
    restored.sidebar.button(key=f"nav_course_{other.id}").click().run()
    assert any("正在进行" in item.value for item in restored.info)
    restored.sidebar.button(key=f"nav_course_{course.id}").click().run()
    assert any("课堂进行中" in item.value for item in restored.success)
    restored.button(key=f"classroom_photo_{course.id}").click().run()
    assert restored.selectbox(key="ai_scope").value == f"course:{course.id}"
    restored.chat_input[0].set_value("这里为什么开路？").run()
    assert len(classroom.get_session(started.id).events) == 1
    assert classroom.get_session(started.id).events[0]["image_count"] == 0

    # 图片仅用于当前 AI 调用；课堂事件保留数量而不保存图片字节。
    png = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
    restored.session_state[f"ai_photo_context_course:{course.id}"] = PhotoImageContext(
        images=(AIImage(filename="课堂.png", mime_type="image/png", data=png),))
    restored.run()
    restored.chat_input[0].set_value("照片里的这一步呢？").run()
    events = classroom.get_session(started.id).events
    assert len(events) == 2 and events[-1]["image_count"] == 1
    assert "images" not in events[-1] and "data" not in events[-1]

    fake.error = "timeout"
    restored.chat_input[0].set_value("失败的一问").run()
    assert len(classroom.get_session(started.id).events) == 2
    fake.error = None
    restored.sidebar.button(key="nav_add_content").click().run()
    restored.selectbox(key="capture_target_course").set_value(course.id).run()
    restored.button(key="capture_text").click().run()
    restored.text_area(key="quick_question").set_value("课堂新题")
    next(button for button in restored.button if button.label == "保存并继续录入").click().run()
    assert any(event["type"] == "problem_created" for event in classroom.get_session(started.id).events)

    fake.structured = ClassSessionSummary(
        session_summary="今天讨论了开路。", topics=["叠加定理"],
        questions_asked=["为什么开路？"], unresolved_points=["还需练习"],
        next_steps=["再做一题"], memory_candidates=[MemoryCandidate(
            type="course", target_id=course.id, content="曾混淆开路",
            reason="本节提问", evidence_keys=[f"EVENT:{started.id}:1"])])
    restored.sidebar.button(key=f"nav_course_{course.id}").click().run()
    restored.button(key=f"classroom_end_{started.id}").click().run()
    restored.button(key=f"classroom_end_confirm_button_{started.id}").click().run()
    ended = classroom.get_session(started.id)
    assert not ended.active and ended.summary is not None
    assert all("answer_text" not in event for event in ended.events)
    assert not restored.exception
    assert any("今天讨论了开路" in item.value for item in restored.markdown)
    assert classroom.get_active_session() is None
    assert MemoryService(session_factory).get_course_memory(course.id) is None

    restored.checkbox(key=f"classroom_candidate_select_{started.id}_"
        + sha256(ended.summary.model_dump_json().encode("utf-8")).hexdigest()[:8]
        + "_0").check()
    next(button for button in restored.button if button.label == "保存选中的学习记忆").click().run()
    assert not restored.exception
    assert classroom.get_session(started.id).applied_candidates
    assert "曾混淆开路" in MemoryService(session_factory).get_course_memory(course.id).notes


def test_classroom_summary_failure_then_retry(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    classroom = ClassroomSessionService(session_factory)
    fake = FakeAIProvider(error="timeout")
    app = _app(services, fake)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.button(key=f"classroom_start_{course.id}").click().run()
    started = classroom.get_active_session()
    app.button(key=f"classroom_end_{started.id}").click().run()
    app.button(key=f"classroom_end_confirm_button_{started.id}").click().run()
    assert not classroom.get_session(started.id).active
    assert classroom.get_session(started.id).summary is None
    assert any("课堂已结束，但 AI 总结生成失败" in item.value for item in app.error)
    fake.error = None
    fake.structured = ClassSessionSummary(session_summary="课堂记录较少。")
    app.button(key=f"classroom_retry_summary_{started.id}").click().run()
    assert classroom.get_session(started.id).summary.session_summary == "课堂记录较少。"
    assert not app.exception
