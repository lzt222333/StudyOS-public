"""临时数据库上的日常录题完整交互测试。"""

import pytest
from streamlit.testing.v1 import AppTest
from tests.test_problem_ui import main_test_app, _button
from tests.test_course_workspace_ui import open_page
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.problem_service import ProblemService
from studyos.services.mistake_service import MistakeService


@pytest.fixture
def capture(session_factory):
    services = (CourseService(session_factory), KnowledgePointService(session_factory),
                ProblemService(session_factory), MistakeService(session_factory))
    course = services[0].create_course("A 电路")
    other = services[0].create_course("B 编程")
    point = services[1].create_knowledge_point(course.id, "叠加定理")
    app = AppTest.from_function(main_test_app, args=services).run()
    assert app.sidebar.button(key="nav_add_content").label == "＋ 添加内容"
    open_page(app, "快速录题")
    return app, services, course, other, point


def test_minimal_save_and_rerun(capture):
    app, services, course, _, _ = capture
    assert any(item.label == "更多选项" and not item.proto.expanded for item in app.expander)
    app.text_area(key="quick_question").set_value("仅题目")
    _button(app, "保存").click().run()
    app.run()
    problems = services[2].list_problems()
    assert len(problems) == 1
    assert (problems[0].course_id, problems[0].answer, problems[0].knowledge_point_id,
            problems[0].chapter, problems[0].difficulty, problems[0].source) == (course.id, None, None, None, 3, None)
    _button(app, "保存").click().run()
    assert len(services[2].list_problems()) == 1
    assert app.error
    assert not app.exception


def test_continue_preserves_metadata_and_course_context(capture):
    app, services, course, other, point = capture
    app.selectbox(key=f"quick_knowledge_{course.id}").set_value(point.id).run()
    app.text_input(key=f"quick_chapter_{course.id}").set_value("第三章").run()
    app.text_input(key=f"quick_source_{course.id}").set_value("课本").run()
    app.selectbox(key=f"quick_difficulty_{course.id}").set_value(4).run()
    app.text_area(key="quick_question").set_value("一道题")
    app.text_area(key="quick_answer").set_value("答案")
    _button(app, "保存并继续录入").click().run()
    assert app.text_area(key="quick_question").value == ""
    assert app.text_area(key="quick_answer").value == ""
    assert app.selectbox(key="quick_course").value == course.id
    assert app.selectbox(key=f"quick_knowledge_{course.id}").value == point.id
    assert app.text_input(key=f"quick_chapter_{course.id}").value == "第三章"
    assert app.text_input(key=f"quick_source_{course.id}").value == "课本"
    assert services[2].list_problems()[0].difficulty == 4
    open_page(app, "首页")
    open_page(app, "快速录题")
    assert app.selectbox(key=f"quick_knowledge_{course.id}").value == point.id
    app.selectbox(key="quick_course").set_value(other.id).run()
    assert app.selectbox(key=f"quick_knowledge_{other.id}").value is None
    assert app.selectbox(key=f"quick_knowledge_{other.id}").disabled
    app.text_area(key="quick_question").set_value("无知识点也可保存")
    _button(app, "保存").click().run()
    assert services[2].list_problems(course_id=other.id)[0].knowledge_point_id is None
    open_page(app, "首页")
    open_page(app, "快速录题")
    assert app.selectbox(key="quick_course").value == other.id
    assert not app.exception


def test_save_then_confirm_mistake(capture):
    app, services, course, _, _ = capture
    app.text_area(key="quick_question").set_value("要记录的错题")
    app.text_area(key="quick_answer").set_value("正确答案")
    _button(app, "保存并加入错题本").click().run()
    problem = services[2].list_problems()[0]
    assert app.session_state["main_navigation"] == "错题"
    assert services[3].list_mistakes() == []
    assert app.selectbox(key="mistake_create_course").value == course.id
    assert app.selectbox(key=f"mistake_create_problem_{course.id}").value == problem.id
    assert app.text_area(key=f"mistake_create_correct_answer_{problem.id}").value == "正确答案"
    app.text_area(key=f"mistake_create_my_answer_{problem.id}").set_value("我的错误答案")
    app.selectbox(key=f"mistake_create_type_{problem.id}").set_value("粗心")
    _button(app, "保存到错题本").click().run()
    app.run()
    assert len(services[3].list_mistakes()) == 1
    assert len(services[2].list_problems()) == 1
    assert not app.exception


def test_batch_preview_select_confirm(capture):
    app, services, course, _, _ = capture
    app.radio(key="quick_mode").set_value("批量粘贴").run()
    app.text_area(key="batch_text").set_value("题目：一\n答案：答\n---\n二\n---\n三").run()
    assert services[2].list_problems() == []
    _button(app, "解析并预览").click().run()
    assert any("检测到 3 道题" == value.value for value in app.subheader)
    assert services[2].list_problems() == []
    app.checkbox[1].uncheck().run()
    _button(app, "确认导入").click().run()
    assert any("成功：2；跳过：1；失败：0" in value.value for value in app.success)
    app.run()
    assert {p.question for p in services[2].list_problems()} == {"一", "三"}
    assert not app.exception


def test_changed_preview_cannot_import_and_duplicate_warning(capture):
    app, services, course, _, _ = capture
    services[2].create_problem(course.id, "重复")
    app.radio(key="quick_mode").set_value("批量粘贴").run()
    app.text_area(key="batch_text").set_value("重复\n---\n重复").run()
    _button(app, "解析并预览").click().run()
    assert len(app.warning) == 2
    app.text_input(key=f"quick_source_{course.id}").set_value("改变来源").run()
    assert not any(button.label == "确认导入" for button in app.button)
    assert len(services[2].list_problems()) == 1


def test_batch_partial_failure(capture, monkeypatch):
    app, services, _, _, _ = capture
    original = services[2].create_problem
    def create(**kwargs):
        if kwargs["question"] == "失败":
            raise RuntimeError("模拟失败")
        return original(**kwargs)
    monkeypatch.setattr(services[2], "create_problem", create)
    app.radio(key="quick_mode").set_value("批量粘贴").run()
    app.text_area(key="batch_text").set_value("一\n---\n失败\n---\n三").run()
    _button(app, "解析并预览").click().run()
    _button(app, "确认导入").click().run()
    assert any("成功：2；跳过：0；失败：1" in value.value for value in app.success)
    assert len(services[2].list_problems()) == 2
    assert not app.exception


def test_library_context_and_mistake_target_survive_navigation(capture):
    app, services, _, other, _ = capture
    open_page(app, "题库")
    app.selectbox(key="problem_filter_course_all").set_value(other.id).run()
    _button(app, "＋ 添加内容").click().run()
    app.selectbox(key="capture_target_course").set_value(other.id).run()
    app.button(key="capture_text").click().run()
    assert app.selectbox(key="quick_course").value == other.id
    app.text_area(key="quick_question").set_value("第二门课程的题目")
    _button(app, "保存并加入错题本").click().run()
    problem = services[2].list_problems()[0]
    open_page(app, "首页")
    open_page(app, "错题")
    assert app.selectbox(key="mistake_create_course").value == other.id
    assert app.selectbox(key=f"mistake_create_problem_{other.id}").value == problem.id
    assert not app.exception
    assert not app.error


def test_deleted_knowledge_is_cleared_and_failed_save_keeps_draft(capture, monkeypatch):
    app, services, course, _, point = capture
    app.selectbox(key=f"quick_knowledge_{course.id}").set_value(point.id).run()
    services[1].delete_knowledge_point(point.id)
    app.run()
    assert app.selectbox(key=f"quick_knowledge_{course.id}").value is None
    def fail(**kwargs):
        raise RuntimeError("模拟数据库失败")
    monkeypatch.setattr(services[2], "create_problem", fail)
    app.text_area(key="quick_question").set_value("不要丢失草稿")
    _button(app, "保存并继续录入").click().run()
    assert app.text_area(key="quick_question").value == "不要丢失草稿"
    assert services[2].list_problems() == []
    assert app.error
    assert not app.exception


def test_library_actions_follow_visible_selection(capture):
    app, services, course, _, _ = capture
    first = services[2].create_problem(course.id, "第一题")
    second = services[2].create_problem(course.id, "第二题")
    open_page(app, "题库")
    app.button(key=f"problem_open_all_{second.id}").click().run()
    assert app.text_area(key=f"problem_edit_question_{second.id}").value == "第二题"
    assert app.selectbox(key=f"problem_delete_selection_{course.id}").value == second.id
    _button(app, "← 返回题目列表").click().run()
    app.text_input(key="problem_search_all").set_value("没有匹配").run()
    assert any(exp.label == "更多操作" for exp in app.expander)
    assert not any(tab.label in {"编辑题目", "删除题目"} for tab in app.tabs)
    assert services[2].get_problem(first.id) is not None
    assert services[2].get_problem(second.id) is not None
    assert not app.exception
