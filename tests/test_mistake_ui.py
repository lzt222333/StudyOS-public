"""Mistake 错题本 Streamlit 页面测试。"""

from sqlalchemy.orm import Session, sessionmaker
from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from tests.test_course_workspace_ui import open_page


def mistake_test_app(
    course_service,
    knowledge_point_service,
    problem_service,
    mistake_service,
):
    """在临时数据库上渲染错题页。"""

    from studyos.ui.app import _show_success
    from studyos.ui.mistake_page import render_mistakes

    _show_success()
    render_mistakes(
        course_service,
        knowledge_point_service,
        problem_service,
        mistake_service,
    )


def main_test_app(
    course_service,
    knowledge_point_service,
    problem_service,
    mistake_service,
):
    """在临时数据库上渲染完整导航。"""

    import streamlit as st

    from studyos.ui.app import _legacy_main as main
    from studyos.ui.remote_auth import AUTH_STATE_KEY, load_password_record, record_fingerprint

    record = load_password_record()
    st.session_state[AUTH_STATE_KEY] = record_fingerprint(record)

    main(
        course_service,
        knowledge_point_service,
        problem_service,
        mistake_service,
    )


def _services(session_factory: sessionmaker[Session]):
    """创建共享同一临时数据库的四个服务。"""

    return (
        CourseService(session_factory),
        KnowledgePointService(session_factory),
        ProblemService(session_factory),
        MistakeService(session_factory),
    )


def _button(app: AppTest, label: str):
    """按稳定按钮文本查找按钮。"""

    return next(button for button in app.button if button.label == label)


def _visible_mistake_ids(app: AppTest) -> list[int]:
    """读取当前错题卡片的稳定 ID。"""

    return [int(button.key.removeprefix("mistake_open_"))
            for button in app.button if button.key and button.key.startswith("mistake_open_")]


def test_mistake_navigation_exists_and_page_opens(
    session_factory: sessionmaker[Session],
) -> None:
    services = _services(session_factory)
    services[0].create_course("电路基础")
    app = AppTest.from_function(main_test_app, args=services).run()

    navigation = app.sidebar.button(key="nav_mistakes")
    assert navigation.label == "错题"

    app = navigation.click().run()

    assert not app.exception
    assert app.header[0].value == "错题"
    assert any("暂无错题记录" in item.value for item in app.markdown)
    assert not any(tab.label in {"错题本", "新增错题", "修改错题", "删除错题"} for tab in app.tabs)


def test_course_without_problems_shows_clear_empty_state(
    session_factory: sessionmaker[Session],
) -> None:
    services = _services(session_factory)
    services[0].create_course("电路基础")
    app = AppTest.from_function(mistake_test_app, args=services).run()

    _button(app, "＋ 新增错题").click().run()
    assert any("该课程暂无题目" in item.value for item in app.markdown)
    assert any("请先通过“＋ 添加内容”保存题目。" in item.value for item in app.caption)
    assert not app.exception


def test_create_mistake_defaults_answer_and_displays_list(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    point = point_service.create_knowledge_point(course.id, "叠加定理")
    problem = problem_service.create_problem(
        course.id,
        "使用叠加定理求电流。",
        answer="I = 2 A",
        knowledge_point_id=point.id,
    )
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    _button(app, "＋ 新增错题").click().run()
    assert (
        app.text_area(key=f"mistake_create_correct_answer_{problem.id}").value
        == "I = 2 A"
    )
    app.text_area(key=f"mistake_create_my_answer_{problem.id}").set_value(
        "I = -2 A"
    )
    app.selectbox(key=f"mistake_create_type_{problem.id}").set_value("计算错误")
    app.text_area(key=f"mistake_create_reason_{problem.id}").set_value(
        "电流方向符号写反。"
    )
    app = _button(app, "保存到错题本").click().run()

    mistakes = mistake_service.list_mistakes()
    assert len(mistakes) == 1
    assert mistakes[0].correct_answer == "I = 2 A"
    assert mistakes[0].mistake_reason == "电流方向符号写反。"
    assert any("错题已记录" in success.value for success in app.success)
    _button(app, "← 返回错题列表").click().run()
    assert _visible_mistake_ids(app) == [mistakes[0].id]
    assert "电路基础" in str([caption.value for caption in app.caption])
    assert not app.exception


def test_status_filter_shows_unresolved_resolved_and_all(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "状态筛选题")
    unresolved = mistake_service.create_mistake(problem.id, mistake_type="粗心")
    resolved = mistake_service.create_mistake(problem.id, mistake_type="计算错误")
    mistake_service.set_resolved(resolved.id, True)
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    assert _visible_mistake_ids(app) == [unresolved.id]

    app = app.segmented_control(key="mistake_status").set_value("已解决").run()
    assert _visible_mistake_ids(app) == [resolved.id]

    app = app.segmented_control(key="mistake_status").set_value("全部").run()
    assert set(_visible_mistake_ids(app)) == {
        unresolved.id,
        resolved.id,
    }
    assert not app.exception


def test_mistake_ui_combines_course_knowledge_type_and_search_filters(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    first_course = course_service.create_course("电路基础")
    second_course = course_service.create_course("程序设计")
    first_point = point_service.create_knowledge_point(
        first_course.id, "叠加定理"
    )
    second_point = point_service.create_knowledge_point(
        second_course.id, "循环结构"
    )
    first_problem = problem_service.create_problem(
        first_course.id,
        "目标电路题",
        knowledge_point_id=first_point.id,
    )
    second_problem = problem_service.create_problem(
        second_course.id,
        "干扰编程题",
        knowledge_point_id=second_point.id,
    )
    target = mistake_service.create_mistake(
        first_problem.id,
        mistake_type="符号约定错误",
        mistake_reason="关键原因：参考方向写反。",
    )
    mistake_service.create_mistake(
        second_problem.id,
        mistake_type="概念错误",
        mistake_reason="其他原因",
    )
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app = app.selectbox(key="mistake_filter_course").set_value(first_course.id).run()
    app = app.selectbox(key="mistake_filter_knowledge").set_value(first_point.id).run()
    app = app.selectbox(key="mistake_filter_type").set_value("符号约定错误").run()
    app = app.text_input(key="mistake_search").set_value("关键原因").run()

    assert _visible_mistake_ids(app) == [target.id]
    assert not app.exception


def test_mistake_ui_edits_reason_and_review_count(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "修改错题")
    mistake = mistake_service.create_mistake(
        problem.id, mistake_reason="原原因"
    )
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"mistake_open_{mistake.id}").click().run()
    app.text_area(key=f"mistake_edit_reason_{mistake.id}").set_value(
        "受控源不应置零。"
    )
    app.number_input(key=f"mistake_edit_review_count_{mistake.id}").set_value(4)
    app = _button(app, "保存修改").click().run()

    updated = mistake_service.get_mistake(mistake.id)
    assert updated is not None
    assert updated.mistake_reason == "受控源不应置零。"
    assert updated.review_count == 4
    assert any("错题记录已修改" in success.value for success in app.success)


def test_mistake_ui_increments_and_toggles_resolved(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "复习状态题")
    mistake = mistake_service.create_mistake(problem.id)
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"mistake_open_{mistake.id}").click().run()
    app = app.button(key=f"mistake_increment_{mistake.id}").click().run()
    updated = mistake_service.get_mistake(mistake.id)
    assert updated is not None
    assert updated.review_count == 1

    app = app.button(key=f"mistake_toggle_resolved_{mistake.id}").click().run()
    updated = mistake_service.get_mistake(mistake.id)
    assert updated is not None
    assert updated.resolved is True

    app = app.button(key=f"mistake_toggle_resolved_{mistake.id}").click().run()
    updated = mistake_service.get_mistake(mistake.id)
    assert updated is not None
    assert updated.resolved is False
    assert not app.exception


def test_delete_mistake_does_not_delete_problem(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "保留题目")
    mistake = mistake_service.create_mistake(problem.id)
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"mistake_open_{mistake.id}").click().run()
    app = app.checkbox(key=f"mistake_delete_confirm_{mistake.id}").check().run()
    app = app.button(key=f"mistake_delete_{mistake.id}").click().run()

    assert mistake_service.get_mistake(mistake.id) is None
    assert problem_service.get_problem(problem.id) is not None
    assert any("错题记录已删除" in success.value for success in app.success)
    assert not app.exception


def test_problem_without_knowledge_point_can_create_mistake(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("程序设计基础（Python）")
    problem = problem_service.create_problem(
        course.id,
        "编写一个求和函数。",
        answer="def total(values):\n    return sum(values)",
    )
    app = AppTest.from_function(
        mistake_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    _button(app, "＋ 新增错题").click().run()
    app.text_area(key=f"mistake_create_my_answer_{problem.id}").set_value(
        "def total(values):\n    return values"
    )
    app.selectbox(key=f"mistake_create_type_{problem.id}").set_value("概念错误")
    app = _button(app, "保存到错题本").click().run()

    created = mistake_service.list_mistakes()
    assert len(created) == 1
    assert created[0].problem.knowledge_point is None
    assert created[0].my_answer == "def total(values):\n    return values"
    assert created[0].mistake_type == "概念错误"
    assert not app.exception


def test_problem_quick_entry_switches_page_and_prefills_problem(
    session_factory: sessionmaker[Session],
) -> None:
    course_service, point_service, problem_service, mistake_service = _services(
        session_factory
    )
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(
        course.id, "快捷加入错题本", answer="标准答案"
    )
    app = AppTest.from_function(
        main_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()
    app = open_page(app, "题库")

    app.button(key=f"problem_open_all_{problem.id}").click().run()
    app = app.button(key=f"problem_add_to_mistakes_{problem.id}").click().run()

    assert app.session_state["main_navigation"] == "错题"
    assert app.selectbox(key="mistake_create_course").value == course.id
    assert (
        app.selectbox(key=f"mistake_create_problem_{course.id}").value
        == problem.id
    )
    assert (
        app.text_area(key=f"mistake_create_correct_answer_{problem.id}").value
        == "标准答案"
    )
    assert mistake_service.list_mistakes() == []
    assert not app.exception
