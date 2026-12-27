"""统一添加内容入口与课程上下文测试。"""

from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from tests.test_problem_ui import main_test_app


def _start(session_factory):
    """用临时数据库启动完整页面。"""

    services = (
        CourseService(session_factory),
        KnowledgePointService(session_factory),
        ProblemService(session_factory),
        MistakeService(session_factory),
    )
    first = services[0].create_course("电路基础")
    second = services[0].create_course("程序设计")
    return AppTest.from_function(main_test_app, args=services).run(), first, second


def test_launcher_requires_explicit_course_and_orders_modes(session_factory):
    app, first, _ = _start(session_factory)
    app.sidebar.button(key="nav_add_content").click().run()
    assert app.header[0].value == "添加内容"
    assert app.selectbox(key="capture_target_course").value is None
    assert all(app.button(key=key).disabled for key in
               ("capture_image", "capture_text", "capture_chat", "capture_batch"))
    labels = [button.label for button in app.button]
    assert labels.index("图片 / 拍照题目") < labels.index("输入文字题目") < labels.index(
        "导入 AI 对话 · 需预览确认"
    )
    app.selectbox(key="capture_target_course").set_value(first.id).run()
    assert not app.button(key="capture_image").disabled
    assert not app.exception


def test_launcher_inherits_course_and_allows_switch(session_factory):
    app, first, second = _start(session_factory)
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    app.sidebar.button(key="nav_add_content").click().run()
    assert app.selectbox(key="capture_target_course").value == first.id
    app.selectbox(key="capture_target_course").set_value(second.id).run()
    app.button(key="capture_text").click().run()
    assert app.selectbox(key="quick_course").value == second.id
    assert app.session_state["capture_mode"] == "text"
    assert not app.exception


def test_image_text_and_batch_use_existing_quick_capture(session_factory):
    app, first, _ = _start(session_factory)
    app.sidebar.button(key="nav_add_content").click().run()
    app.selectbox(key="capture_target_course").set_value(first.id).run()
    for button_key, expected_mode, expected_quick_mode in (
        ("capture_image", "image", "单题录入"),
        ("capture_text", "text", "单题录入"),
        ("capture_batch", "batch", "批量粘贴"),
    ):
        app.button(key=button_key).click().run()
        assert app.session_state["capture_mode"] == expected_mode
        assert app.radio(key="quick_mode").value == expected_quick_mode
        assert app.selectbox(key="quick_course").value == first.id
        app.sidebar.button(key="nav_add_content").click().run()
    assert not app.exception


def test_chat_mode_opens_existing_preview_flow(session_factory):
    app, first, _ = _start(session_factory)
    app.sidebar.button(key="nav_add_content").click().run()
    app.selectbox(key="capture_target_course").set_value(first.id).run()
    app.button(key="capture_chat").click().run()
    assert app.header[0].value == "AI 聊天记录导入"
    assert app.selectbox(key="chat_import_course_id").value == first.id
    assert app.button(key="chat_import_parse")
    assert not app.exception
