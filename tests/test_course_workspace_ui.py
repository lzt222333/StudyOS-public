"""课程层级、派生章节与双视角的临时数据库交互测试。"""

import pytest
from streamlit.testing.v1 import AppTest

from studyos.database.models import KnowledgePoint
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.problem_service import ProblemService
from studyos.services.mistake_service import MistakeService
from studyos.ui.course_workspace import build_course_chapters
from studyos.ui.navigation import course_navigation_labels
from tests.test_problem_ui import main_test_app, _button


@pytest.fixture
def workspace(session_factory):
    services = (CourseService(session_factory), KnowledgePointService(session_factory),
                ProblemService(session_factory), MistakeService(session_factory))
    first = services[0].create_course("A 课程", teacher="教师甲", semester="2026-Fall")
    second = services[0].create_course("B 课程")
    return services, first, second


def start(services):
    return AppTest.from_function(main_test_app, args=services).run()


def open_page(app, page):
    """通过当前导航切换全局页面。"""
    if page == "快速录题":
        app.sidebar.button(key="nav_add_content").click().run()
        chooser = app.selectbox(key="capture_target_course")
        if chooser.value is None:
            chooser.select(chooser.options[1]).run()
        return app.button(key="capture_text").click().run()
    keys = {"首页": "nav_home",
            "知识点": "nav_knowledge", "题库": "nav_problems",
            "错题": "nav_mistakes", "聊天记录导入": "nav_chat_import",
            "课表导入": "nav_timetable_import"}
    return app.sidebar.button(key=keys[page]).click().run()


def test_navigation_is_dynamic_and_management_survives(workspace):
    services, first, second = workspace
    app = start(services)
    assert app.sidebar.expander[0].label == "课程"
    assert not app.sidebar.expander[0].proto.expanded
    assert app.sidebar.button(key="nav_course_management").label == "课程管理"
    for course in [first, second]:
        assert app.sidebar.button(key=f"nav_course_{course.id}").label == course.name
    third = services[0].create_course("C 新课程")
    app.run()
    assert app.sidebar.button(key=f"nav_course_{third.id}").label == third.name
    services[0].update_course(third.id, name="C 重命名")
    app.run()
    assert app.sidebar.button(key=f"nav_course_{third.id}").label == "C 重命名"
    app.sidebar.button(key="nav_course_management").click().run()
    assert app.header[0].value == "课程管理"
    assert {tab.label for tab in app.tabs} >= {"新增课程", "修改课程", "删除课程"}
    assert not app.exception and not app.error


def test_duplicate_names_are_distinct(workspace):
    services, first, _ = workspace
    same_name = services[0].create_course(first.name, semester="2027-Spring")
    identical = services[0].create_course(first.name, semester=first.semester)
    labels = course_navigation_labels(services[0].list_courses())
    assert len(set(labels.values())) == len(labels)
    assert "2027-Spring" in labels[same_name.id]
    assert str(first.id) in labels[first.id]
    app = start(services)
    app.sidebar.button(key=f"nav_course_{identical.id}").click().run()
    assert app.session_state["selected_course_id"] == identical.id
    assert not app.exception and not app.error


def test_workspace_management_menu_opens_existing_forms(workspace):
    services, first, _ = workspace
    app = start(services)
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    _button(app, "编辑课程").click().run()
    assert app.header[0].value == "课程管理"
    assert app.session_state["course_management_tabs"] == "修改课程"
    assert app.selectbox(key="course_edit_selection").value == first.id
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    _button(app, "删除课程").click().run()
    assert app.session_state["course_management_tabs"] == "删除课程"
    assert app.selectbox(key="course_delete_selection").value == first.id
    assert services[0].get_course(first.id) is not None
    assert not app.exception


def test_chapters_aggregate_existing_fields_and_order(workspace):
    services, course, _ = workspace
    first = services[1].create_knowledge_point(course.id, "知识点一", chapter="第一章")
    second = services[1].create_knowledge_point(course.id, "知识点二", chapter="第二章")
    problem = services[2].create_problem(course.id, "题目一", chapter="第一章")
    unassigned = services[2].create_problem(course.id, "题目未分章节")
    result = build_course_chapters(services[1].list_knowledge_points(course_id=course.id),
                                  services[2].list_problems(course_id=course.id))
    assert [chapter.name for chapter in result] == ["第一章", "第二章", None]
    assert [point.id for point in result[0].knowledge_points] == [first.id]
    assert [point.id for point in result[1].knowledge_points] == [second.id]
    assert [item.id for item in result[0].problems] == [problem.id]
    assert [item.id for item in result[2].problems] == [unassigned.id]


def test_unassigned_is_distinct_from_literal_chapter_name():
    points = [KnowledgePoint(name="A", chapter="未分章节"), KnowledgePoint(name="B", chapter=None)]
    result = build_course_chapters(points, [])
    assert [chapter.name for chapter in result] == ["未分章节", None]
    assert len(result[0].knowledge_points) == len(result[1].knowledge_points) == 1
    assert build_course_chapters([], []) == []


def test_workspace_tabs_isolation_and_no_course_selectors(workspace):
    services, first, second = workspace
    services[1].create_knowledge_point(first.id, "仅 A 的知识点", chapter="第一章")
    services[1].create_knowledge_point(second.id, "仅 B 的知识点")
    services[2].create_problem(first.id, "仅 A 的题目", chapter="第一章")
    services[2].create_problem(second.id, "仅 B 的题目")
    app = start(services)
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    assert app.header[0].value == first.name
    assert {tab.label for tab in app.tabs} >= {"概览", "章节", "知识点", "题目"}
    assert app.session_state["selected_course_id"] == first.id
    assert not any("当前位置" in caption.value for caption in app.sidebar.caption)
    assert not any(widget.label == "课程" for widget in app.selectbox)
    shown = str([button.label for button in app.button]) + str([text.value for text in app.text])
    assert "仅 A 的知识点" in shown and "仅 A 的题目" in shown
    assert "仅 B 的知识点" not in shown and "仅 B 的题目" not in shown
    app.sidebar.button(key=f"nav_course_{second.id}").click().run()
    assert app.header[0].value == second.name
    assert "仅 A 的题目" not in str([button.label for button in app.button])
    assert not app.exception and not app.error


@pytest.mark.parametrize("content", ["empty", "points", "problems"])
def test_empty_and_unassigned_content(workspace, content):
    services, first, _ = workspace
    if content == "points":
        services[1].create_knowledge_point(first.id, "未分章知识点")
    if content == "problems":
        services[2].create_problem(first.id, "只有题目")
    app = start(services)
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    if content == "empty":
        assert any("这门课程还没有学习内容" in item.value for item in app.markdown)
        _button(app, "添加知识点").click().run()
        assert app.session_state[f"workspace_tabs_{first.id}"] == "知识点"
        assert any(button.label == "＋ 添加内容" for button in app.button)
    else:
        assert any("未分章节" in button.label for button in app.button) or any(
            "未分章节" in radio.options for radio in app.radio
        )
    assert not app.exception and not app.error


@pytest.mark.parametrize("missing", ["deleted", "invalid", "none"])
def test_missing_course_falls_back(workspace, missing):
    services, first, _ = workspace
    app = start(services)
    app.sidebar.button(key=f"nav_course_{first.id}").click().run()
    if missing == "deleted":
        services[0].delete_course(first.id)
    else:
        app.session_state["selected_course_id"] = 999999 if missing == "invalid" else None
    app.run()
    assert app.header[0].value == "课程管理"
    assert app.session_state["course_route"] == "课程管理"
    assert "selected_course_id" not in app.session_state
    assert not app.exception and not app.error


def test_workspace_quick_capture_and_global_entry(workspace):
    services, _, second = workspace
    app = start(services)
    app.sidebar.button(key=f"nav_course_{second.id}").click().run()
    _button(app, "＋ 添加内容").click().run()
    app.button(key="capture_text").click().run()
    assert app.selectbox(key="quick_course").value == second.id
    app.sidebar.button(key=f"nav_course_{second.id}").click().run()
    open_page(app, "快速录题")
    assert app.selectbox(key="quick_course").value == second.id
    assert not app.exception and not app.error


def test_chapter_problem_link_opens_correct_problem(workspace):
    services, _, course = workspace
    problem = services[2].create_problem(course.id, "章节题目", chapter="第三章")
    app = start(services)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.button(key=f"chapter_problem_{problem.id}").click().run()
    assert app.header[0].value == course.name
    assert app.session_state[f"workspace_tabs_{course.id}"] == "题目"
    assert app.session_state[f"problem_detail_selection_{course.id}"] == problem.id
    assert any("章节题目" in text.value for text in app.text)
    assert not app.exception and not app.error


def test_global_pages_search_across_courses_and_edit(workspace):
    services, first, second = workspace
    point_a = services[1].create_knowledge_point(first.id, "知识点甲")
    point_b = services[1].create_knowledge_point(second.id, "知识点乙")
    problem_a = services[2].create_problem(first.id, "题目甲", knowledge_point_id=point_a.id)
    problem_b = services[2].create_problem(second.id, "题目乙", knowledge_point_id=point_b.id)
    app = start(services)
    assert {item.label for item in app.sidebar.expander} >= {"课程", "更多"}
    open_page(app, "知识点")
    assert app.button(key=f"knowledge_open_all_{point_a.id}")
    assert app.button(key=f"knowledge_open_all_{point_b.id}")
    app.text_input(key="knowledge_search_all").set_value("知识点乙").run()
    assert app.button(key=f"knowledge_open_all_{point_b.id}")
    assert not any(button.key == f"knowledge_open_all_{point_a.id}" for button in app.button)
    app.text_input(key="knowledge_search_all").set_value("").run()
    app.selectbox(key="knowledge_filter_course_all").set_value(first.id).run()
    assert app.button(key=f"knowledge_open_all_{point_a.id}")
    assert not any(button.key == f"knowledge_open_all_{point_b.id}" for button in app.button)
    open_page(app, "题库")
    assert app.button(key=f"problem_open_all_{problem_a.id}")
    assert app.button(key=f"problem_open_all_{problem_b.id}")
    app.text_input(key="problem_search_all").set_value("题目乙").run()
    assert app.button(key=f"problem_open_all_{problem_b.id}")
    assert not any(button.key == f"problem_open_all_{problem_a.id}" for button in app.button)
    app.button(key=f"problem_open_all_{problem_b.id}").click().run()
    app.text_area(key=f"problem_edit_question_{problem_b.id}").set_value("题目乙已更新")
    _button(app, "保存修改").click().run()
    assert services[2].get_problem(problem_b.id).question == "题目乙已更新"
    assert services[2].get_problem(problem_a.id).question == "题目甲"
    assert not app.exception and not app.error


def test_workspace_knowledge_crud_stays_in_current_course(workspace):
    services, _, course = workspace
    app = start(services)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    next(widget for widget in app.text_input if widget.label == "知识点名称 *").set_value("本课程新增知识点")
    _button(app, "创建知识点").click().run()
    point = services[1].list_knowledge_points()[0]
    assert point.course_id == course.id
    app.button(key=f"knowledge_open_{course.id}_{point.id}").click().run()
    next(widget for widget in app.slider if widget.label == "掌握度").set_value(75)
    _button(app, "保存修改").click().run()
    assert services[1].get_knowledge_point(point.id).mastery == 75
    app.checkbox(key=f"knowledge_delete_confirm_{point.id}").check().run()
    _button(app, "删除知识点").click().run()
    assert services[1].get_knowledge_point(point.id) is None
    assert not app.exception and not app.error


def test_workspace_problem_filters_edit_and_mistake_handoff(workspace):
    services, course, other = workspace
    point = services[1].create_knowledge_point(course.id, "本课程知识点")
    target = services[2].create_problem(course.id, "目标题目", chapter="第二章",
        difficulty=4, knowledge_point_id=point.id)
    services[2].create_problem(course.id, "干扰题目")
    services[2].create_problem(other.id, "其他课程目标题目", chapter="第二章", difficulty=4)
    app = start(services)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.selectbox(key=f"problem_knowledge_filter_{course.id}").set_value(("point", point.id)).run()
    app.selectbox(key=f"problem_difficulty_filter_{course.id}").set_value(4).run()
    app.selectbox(key=f"problem_chapter_filter_{course.id}").set_value("第二章").run()
    app.text_input(key=f"problem_search_{course.id}").set_value("目标").run()
    assert app.button(key=f"problem_open_{course.id}_{target.id}")
    assert {button.key for button in app.button
            if button.key and button.key.startswith(f"problem_open_{course.id}_")} == {
                f"problem_open_{course.id}_{target.id}"
            }
    app.button(key=f"problem_open_{course.id}_{target.id}").click().run()
    app.text_area(key=f"problem_edit_answer_{target.id}").set_value("补充答案")
    app.button(key=f"FormSubmitter:problem_edit_form_{target.id}-保存修改").click().run()
    assert services[2].get_problem(target.id).answer == "补充答案"
    app.button(key=f"problem_add_to_mistakes_{target.id}").click().run()
    assert app.header[0].value == "错题"
    assert app.selectbox(key=f"mistake_create_problem_{course.id}").value == target.id
    assert services[3].list_mistakes() == []
    assert not app.exception and not app.error


def test_workspace_problem_delete(workspace):
    services, course, _ = workspace
    problem = services[2].create_problem(course.id, "临时题目")
    app = start(services)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.button(key=f"problem_open_{course.id}_{problem.id}").click().run()
    app.checkbox(key=f"problem_delete_confirm_{problem.id}").check().run()
    app.button(key=f"problem_delete_{problem.id}").click().run()
    assert services[2].get_problem(problem.id) is None
    assert any("这门课程还没有学习内容" in item.value for item in app.markdown)
    assert not app.exception and not app.error
