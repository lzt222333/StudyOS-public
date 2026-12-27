"""全局任务导航、课程上下文与统一危险操作的临时数据库测试。"""

from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_attachment_service import ProblemAttachmentService
from studyos.services.problem_service import ProblemService
from studyos.storage.attachment_storage import AttachmentStorage
from tests.test_problem_attachment_service import upload
from tests.test_problem_ui import main_test_app


def _start(session_factory, tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    services = (
        CourseService(session_factory), KnowledgePointService(session_factory),
        ProblemService(session_factory, storage), MistakeService(session_factory),
    )
    return AppTest.from_function(main_test_app, args=services).run(), services, storage


def _go(app, key):
    return app.sidebar.button(key=key).click().run()


def test_navigation_groups_priority_and_all_pages(session_factory, tmp_path):
    app, services, _ = _start(session_factory, tmp_path)
    assert app.sidebar.button[0].label == "＋ 添加内容"
    assert [group.label for group in app.sidebar.expander] == ["课程", "更多"]
    assert app.sidebar.button(key="nav_course_management").label == "课程管理"
    for key, label in (("nav_knowledge", "知识点"), ("nav_problems", "题库"),
                       ("nav_mistakes", "错题"), ("nav_chat_import", "AI 聊天导入"),
                       ("nav_timetable_import", "课表导入")):
        assert app.sidebar.button(key=key).label == label

    for key, title in (("nav_add_content", "添加内容"),
                       ("nav_home", "首页"),
                       ("nav_course_management", "课程管理"),
                       ("nav_knowledge", "知识点"),
                       ("nav_problems", "题库"),
                       ("nav_mistakes", "错题"),
                       ("nav_chat_import", "AI 聊天记录导入"),
                       ("nav_timetable_import", "课表导入")):
        app = _go(app, key)
        assert app.header[0].value == title
        assert not app.exception
    long_name = "习近平新时代中国特色社会主义思想概论"
    course = services[0].create_course(long_name)
    app.run()
    assert app.sidebar.button(key=f"nav_course_{course.id}").label == long_name
    app = _go(app, f"nav_course_{course.id}")
    assert app.header[0].value == long_name
    assert not any("当前位置" in item.value for item in app.sidebar.caption)
    assert not app.exception


def test_course_defaults_and_global_library_remains_switchable(session_factory, tmp_path):
    app, services, _ = _start(session_factory, tmp_path)
    first = services[0].create_course("电路基础")
    second = services[0].create_course("程序设计基础（Python）")
    services[2].create_problem(second.id, "第二门课的题")
    app.run()
    app = _go(app, f"nav_course_{first.id}")
    app = _go(app, "nav_add_content")
    assert app.selectbox(key="capture_target_course").value == first.id
    app.button(key="capture_text").click().run()
    assert app.selectbox(key="quick_course").value == first.id
    app = _go(app, f"nav_course_{first.id}")
    app.button(key="nav_chat_import").click().run()
    assert app.selectbox(key="chat_import_course_id").value == first.id
    app = _go(app, "nav_problems")
    assert app.selectbox(key="problem_filter_course_all").value is None
    assert not any("当前课程：" in item.value for item in app.sidebar.caption)
    app.selectbox(key="problem_filter_course_all").set_value(second.id).run()
    assert any("第二门课的题" in button.label for button in app.button)
    app.selectbox(key="problem_filter_course_all").set_value(None).run()
    assert any("第二门课的题" in button.label for button in app.button)
    assert not app.exception


def test_empty_pages_explain_next_step(session_factory, tmp_path):
    app, _, _ = _start(session_factory, tmp_path)
    assert any("还没有课程" in item.value for item in app.markdown)
    assert not app.info
    for key in ("nav_add_content", "nav_knowledge", "nav_problems", "nav_chat_import"):
        app = _go(app, key)
        assert any("课程" in item.value for item in app.markdown)
        assert any("创建" in item.value or "导入" in item.value for item in app.caption)
        assert not app.info
        assert not app.exception
    app = _go(app, "nav_mistakes")
    assert any("暂无错题记录" in item.value for item in app.markdown)
    assert any("加入错题本" in item.value for item in app.caption)
    assert not app.info


def test_chat_without_user_candidate_explains_next_step(session_factory, tmp_path):
    app, services, _ = _start(session_factory, tmp_path)
    services[0].create_course("电路基础")
    app.run()
    app = _go(app, "nav_chat_import")
    app.text_area(key="chat_import_text").set_value("Assistant:\n你好。\nSystem:\n只作背景。")
    app.button(key="chat_import_parse").click().run()
    assert any("没有可导入的问答候选" in item.value for item in app.markdown)
    assert any("重新解析" in item.value for item in app.caption)
    assert services[2].list_problems() == []
    assert not app.exception


def test_deleted_course_clears_global_filters(session_factory, tmp_path):
    app, services, _ = _start(session_factory, tmp_path)
    removed = services[0].create_course("临时课程")
    services[0].create_course("保留课程")
    app.run()
    app = _go(app, "nav_knowledge")
    app.selectbox(key="knowledge_filter_course_all").set_value(removed.id).run()
    services[0].delete_course(removed.id)
    app.run()
    assert app.selectbox(key="knowledge_filter_course_all").value is None

    removed = services[0].create_course("另一门临时课程")
    app = _go(app, "nav_mistakes")
    app.selectbox(key="mistake_filter_course").set_value(removed.id).run()
    services[0].delete_course(removed.id)
    app.run()
    assert app.selectbox(key="mistake_filter_course").value is None
    assert not app.exception


def test_course_problem_mistake_and_image_delete_need_confirmation(session_factory, tmp_path):
    app, services, storage = _start(session_factory, tmp_path)
    disposable = services[0].create_course("待删除课程")
    course = services[0].create_course("电路基础")
    problem = services[2].create_problem(course.id, "待删除题目")
    other = services[2].create_problem(course.id, "有错题记录的题目")
    mistake = services[3].create_mistake(other.id)
    attachment_service = ProblemAttachmentService(services[2]._session_factory, storage)
    attachment_service.add_images(other.id, [upload("PNG", "待删除图片.png")])
    attachment_id = services[2].get_problem(other.id).attachments[0].id
    app.run()

    app = _go(app, "nav_course_management")
    app.selectbox(key="course_delete_selection").set_value(disposable.id).run()
    next(button for button in app.button if button.label == "删除课程").click().run()
    assert services[0].get_course(disposable.id) is not None
    app.checkbox(key=f"course_delete_confirm_{disposable.id}").check().run()
    next(button for button in app.button if button.label == "删除课程").click().run()
    assert services[0].get_course(disposable.id) is None

    app = _go(app, "nav_problems")
    app.button(key=f"problem_open_all_{problem.id}").click().run()
    app.button(key=f"problem_delete_{problem.id}").click().run()
    assert services[2].get_problem(problem.id) is not None
    app.checkbox(key=f"problem_delete_confirm_{problem.id}").check().run()
    app.button(key=f"problem_delete_{problem.id}").click().run()
    assert services[2].get_problem(problem.id) is None

    app.button(key=f"problem_open_all_{other.id}").click().run()
    app.button(key=f"problem_attachment_delete_{attachment_id}").click().run()
    assert len(services[2].get_problem(other.id).attachments) == 1
    app.checkbox(key=f"problem_attachment_confirm_{attachment_id}").check().run()
    app.button(key=f"problem_attachment_delete_{attachment_id}").click().run()
    assert services[2].get_problem(other.id).attachments == []

    app = _go(app, "nav_mistakes")
    app.button(key=f"mistake_open_{mistake.id}").click().run()
    app.button(key=f"mistake_delete_{mistake.id}").click().run()
    assert services[3].get_mistake(mistake.id) is not None
    app.checkbox(key=f"mistake_delete_confirm_{mistake.id}").check().run()
    app.button(key=f"mistake_delete_{mistake.id}").click().run()
    assert services[3].get_mistake(mistake.id) is None
    assert not app.exception
