"""正式管理入口在临时数据库上的回归测试。"""

from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.services.conversation_service import ConversationService


def _app(session_factory):
    services = (CourseService(session_factory), KnowledgePointService(session_factory),
                ProblemService(session_factory), MistakeService(session_factory))

    def entry(*args):
        import streamlit as st
        from studyos.ui.app import main
        from studyos.ui.remote_auth import AUTH_STATE_KEY, load_password_record, record_fingerprint

        st.session_state[AUTH_STATE_KEY] = record_fingerprint(load_password_record())
        main(*args)

    return AppTest.from_function(entry, args=services).run(), services


def test_admin_navigation_and_all_pages(session_factory):
    app, _ = _app(session_factory)
    assert [button.label for button in app.sidebar.button] == [
        "概览", "数据", "AI 调试", "系统", "退出登录"]
    assert app.header[0].value == "概览"
    assert not any("添加内容" in item.value or "欢迎回来" in item.value
                   for item in app.markdown)
    assert not app.exception
    for page in ("数据", "AI 调试", "系统"):
        app.sidebar.button(key=f"admin_nav_{page}").click().run()
        assert app.header[0].value == page
        assert not app.exception


def test_admin_data_inspectors_and_course_detail(session_factory):
    app, services = _app(session_factory)
    course = services[0].create_course("电路基础")
    services[1].create_knowledge_point(course.id, "电压")
    services[2].create_problem(course.id, "欧姆定律？")
    app.sidebar.button(key="admin_nav_数据").click().run()
    assert app.selectbox(key="admin_entity").value == "课程"
    assert app.selectbox(key="admin_course_section").options == [
        "基本信息", "知识点", "题目", "错题", "课堂记录"]
    assert not app.exception
    for entity in ("知识点", "题目", "错题", "对话", "学习记忆", "课堂记录"):
        app.selectbox(key="admin_entity").set_value(entity).run()
        assert not app.exception


def test_imports_exist_only_under_system(session_factory):
    app, _ = _app(session_factory)
    assert not any("导入" in button.label for button in app.sidebar.button)
    app.sidebar.button(key="admin_nav_系统").click().run()
    assert "导入" in [item.label for item in app.expander]
    assert any(item.options == ["课表", "AI 聊天记录", "Memory Seed"]
               for item in app.selectbox)


def test_admin_ai_context_uses_fake_provider_only(session_factory):
    app, services = _app(session_factory)
    services[0].create_course("电路基础")
    app.sidebar.button(key="admin_nav_AI 调试").click().run()
    next(button for button in app.button if button.label == "构建 Context").click().run()
    assert not app.exception
    assert any("Truncation" in item.value for item in app.caption)
    next(button for button in app.button if button.label == "运行 Fake Provider 测试").click().run()
    assert not app.exception


def test_admin_conversation_inspector_is_read_only(session_factory):
    app, services = _app(session_factory)
    service = ConversationService(session_factory)
    conversation, user = service.create_user_message(
        conversation_id=None, client_message_id="admin-test-message", text="电流源置零",
        uploads=[])
    service.save_assistant(conversation.id, user.id, "开路。")
    app.sidebar.button(key="admin_nav_数据").click().run()
    app.selectbox(key="admin_entity").set_value("对话").run()
    assert not app.exception
    assert app.selectbox(key="admin_conversation_detail").value.id == conversation.id
    assert len(service.messages(conversation.id)[0]) == 2
    app.sidebar.button(key="admin_nav_AI 调试").click().run()
    next(item for item in app.selectbox if item.label == "范围").set_value("Conversation").run()
    next(button for button in app.button if button.label == "构建 Context").click().run()
    assert not app.exception
    assert len(service.messages(conversation.id)[0]) == 2
    assert any("Truncation" in item.value for item in app.caption)
