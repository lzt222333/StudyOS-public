"""Problem 题库 Streamlit 页面测试。"""

from sqlalchemy.orm import Session, sessionmaker
from streamlit.testing.v1 import AppTest

from studyos.database.models import Mistake
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def problem_test_app(
    course_service,
    knowledge_point_service,
    problem_service,
    mistake_service,
):
    """在临时数据库上渲染题库页。"""

    from studyos.ui.app import _show_success, render_problems

    _show_success()
    render_problems(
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
    """用可注入服务渲染完整导航。"""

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


def _button(app: AppTest, label: str):
    """按稳定按钮文本查找按钮。"""

    return next(button for button in app.button if button.label == label)


def test_problem_navigation_exists_and_page_opens(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course_service.create_course("电路基础")
    app = AppTest.from_function(
        main_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    navigation = app.sidebar.button(key="nav_problems")
    assert navigation.label == "题库"

    app = navigation.click().run()

    assert not app.exception
    assert app.header[0].value == "题库"
    assert app.text_input(key="problem_search_all")
    assert app.selectbox(key="problem_filter_course_all").value is None


def test_course_without_knowledge_points_can_add_and_view_problem(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course = course_service.create_course("程序设计基础（Python）")
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.selectbox(key="problem_create_course").set_value(course.id).run()
    assert any("仍可以先保存题目" in item.value for item in app.caption)
    app.text_input(key=f"problem_create_chapter_{course.id}").set_value("函数")
    app.text_area(key=f"problem_create_question_{course.id}").set_value(
        "编写一个函数判断整数是否为素数。"
    )
    app.text_area(key=f"problem_create_answer_{course.id}").set_value(
        "def is_prime(number):\n    return number >= 2"
    )
    app = _button(app, "添加题目").click().run()

    problems = problem_service.list_problems(course_id=course.id)
    assert len(problems) == 1
    assert problems[0].knowledge_point_id is None
    assert problems[0].answer == "def is_prime(number):\n    return number >= 2"
    assert any("题目已保存" in success.value for success in app.success)
    assert app.button(key=f"problem_open_all_{problems[0].id}")
    app.button(key=f"problem_open_all_{problems[0].id}").click().run()
    assert any(
        "编写一个函数判断整数是否为素数" in text.value for text in app.text
    )
    assert any(expander.label == "查看答案" for expander in app.expander)


def test_problem_knowledge_options_are_limited_to_selected_course(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    first_course = course_service.create_course("A 课程")
    second_course = course_service.create_course("B 课程")
    first_point = point_service.create_knowledge_point(first_course.id, "A 知识点")
    point_service.create_knowledge_point(second_course.id, "B 知识点")
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app = app.selectbox(key="problem_create_course").set_value(first_course.id).run()
    knowledge_widget = app.selectbox(key=f"problem_create_knowledge_{first_course.id}")

    assert knowledge_widget.options == [
        "不关联知识点",
        f"A 知识点 (ID: {first_point.id})",
    ]
    knowledge_widget.set_value(first_point.id)
    app.text_area(key=f"problem_create_question_{first_course.id}").set_value(
        "只关联 A 课程知识点的题目"
    )
    app = _button(app, "添加题目").click().run()

    created = problem_service.list_problems(course_id=first_course.id)
    assert len(created) == 1
    assert created[0].knowledge_point_id == first_point.id
    assert not app.exception


def test_problem_search_updates_list(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course = course_service.create_course("电路基础")
    problem_service.create_problem(course.id, "使用叠加定理计算电流。")
    problem_service.create_problem(course.id, "计算戴维南等效电阻。")
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    assert len([button for button in app.button if button.key and button.key.startswith("problem_open_all_")]) == 2
    app = app.text_input(key="problem_search_all").set_value("叠加").run()
    results = [button for button in app.button if button.key and button.key.startswith("problem_open_all_")]
    assert len(results) == 1
    assert "叠加定理" in results[0].label
    assert not app.exception


def test_global_filter_survives_open_and_return(
    session_factory: sessionmaker[Session],
) -> None:
    """题库只需点击一次进入详情，返回后保留筛选。"""

    services = (
        CourseService(session_factory), KnowledgePointService(session_factory),
        ProblemService(session_factory), MistakeService(session_factory),
    )
    first = services[0].create_course("电路基础")
    second = services[0].create_course("程序设计")
    first_point = services[1].create_knowledge_point(first.id, "电路知识点")
    second_point = services[1].create_knowledge_point(second.id, "程序知识点")
    services[2].create_problem(first.id, "电路目标题", chapter="电路章",
                               knowledge_point_id=first_point.id)
    target = services[2].create_problem(second.id, "程序目标题", chapter="程序章",
                                        knowledge_point_id=second_point.id)
    app = AppTest.from_function(problem_test_app, args=services).run()
    app.selectbox(key="problem_filter_course_all").set_value(second.id).run()
    point_options = app.selectbox(key="problem_knowledge_filter_all").options
    assert any("程序知识点" in option for option in point_options)
    assert not any("电路知识点" in option for option in point_options)
    assert app.selectbox(key="problem_chapter_filter_all").options == ["全部章节", "程序章"]
    app.text_input(key="problem_search_all").set_value("目标").run()
    assert app.button(key=f"problem_open_all_{target.id}")
    assert len([button for button in app.button
                if button.key and button.key.startswith("problem_open_all_")]) == 1
    app.button(key=f"problem_open_all_{target.id}").click().run()
    assert any("程序目标题" in item.value for item in app.text)
    _button(app, "← 返回题目列表").click().run()
    assert app.selectbox(key="problem_filter_course_all").value == second.id
    assert app.text_input(key="problem_search_all").value == "目标"
    assert app.button(key=f"problem_open_all_{target.id}")
    assert not app.exception


def test_problem_ui_updates_and_clears_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course = course_service.create_course("电路基础")
    point = point_service.create_knowledge_point(course.id, "叠加定理")
    problem = problem_service.create_problem(
        course.id, "原题目", knowledge_point_id=point.id, answer="原答案"
    )
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"problem_open_all_{problem.id}").click().run()
    app.selectbox(key=f"problem_edit_knowledge_{problem.id}").select(
        "不关联知识点"
    )
    app.text_area(key=f"problem_edit_question_{problem.id}").set_value("修改后的题目")
    app.text_area(key=f"problem_edit_answer_{problem.id}").set_value("修改后的答案")
    app = _button(app, "保存修改").click().run()

    updated = problem_service.get_problem(problem.id)
    assert updated is not None
    assert updated.question == "修改后的题目"
    assert updated.answer == "修改后的答案"
    assert updated.knowledge_point_id is None
    assert any("题目已更新" in success.value for success in app.success)


def test_problem_ui_deletes_problem_without_dependencies(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "待删除题目")
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"problem_open_all_{problem.id}").click().run()
    app.checkbox(key=f"problem_delete_confirm_{problem.id}").check()
    app = app.button(key=f"problem_delete_{problem.id}").click().run()

    assert problem_service.get_problem(problem.id) is None
    assert any("题目已删除" in success.value for success in app.success)


def test_problem_ui_shows_mistake_dependency_error(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    problem_service = ProblemService(session_factory)
    mistake_service = MistakeService(session_factory)
    course = course_service.create_course("电路基础")
    problem = problem_service.create_problem(course.id, "受保护题目")
    with session_factory() as session:
        session.add(Mistake(problem_id=problem.id, my_answer="错误答案"))
        session.commit()
    app = AppTest.from_function(
        problem_test_app,
        args=(course_service, point_service, problem_service, mistake_service),
    ).run()

    app.button(key=f"problem_open_all_{problem.id}").click().run()
    app.checkbox(key=f"problem_delete_confirm_{problem.id}").check()
    app = app.button(key=f"problem_delete_{problem.id}").click().run()

    assert any("已关联错题记录" in error.value for error in app.error)
    assert problem_service.get_problem(problem.id) is not None
    assert not app.exception
