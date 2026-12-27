"""Streamlit UI 纯辅助函数测试。"""

from streamlit.testing.v1 import AppTest
from sqlalchemy.orm import Session, sessionmaker

from studyos.database.models import Course, KnowledgePoint, Problem
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.ui.app import (
    average_mastery,
    course_label,
    course_table_rows,
    knowledge_point_label,
    knowledge_point_table_rows,
)


def course_test_app(course_service):
    """在临时数据库上渲染课程页。"""

    from studyos.ui.app import render_courses

    render_courses(course_service)


def knowledge_test_app(course_service, knowledge_point_service):
    """在临时数据库上渲染知识点页。"""

    from studyos.ui.app import render_knowledge_points

    render_knowledge_points(course_service, knowledge_point_service)


def test_course_label() -> None:
    course = Course(id=1, name="电路基础")
    assert course_label(course) == "电路基础 (ID: 1)"


def test_knowledge_point_label() -> None:
    knowledge_point = KnowledgePoint(id=2, course_id=1, name="戴维南定理")
    assert knowledge_point_label(knowledge_point) == "戴维南定理 (ID: 2)"


def test_course_table_rows_replace_optional_none_with_blank() -> None:
    courses = [Course(id=1, name="电路基础", language="ru")]
    assert course_table_rows(courses) == [
        {
            "课程名称": "电路基础",
            "课程代码": "",
            "教师": "",
            "语言": "俄语",
            "学期": "",
        }
    ]


def test_knowledge_point_table_rows() -> None:
    knowledge_points = [
        KnowledgePoint(
            id=1,
            course_id=1,
            name="叠加定理",
            chapter="线性电路定理",
            importance=5,
            mastery=10,
        )
    ]
    assert knowledge_point_table_rows(knowledge_points) == [
        {
            "ID": 1,
            "章节": "线性电路定理",
            "名称": "叠加定理",
            "重要程度": 5,
            "掌握度": 10,
        }
    ]


def test_average_mastery() -> None:
    knowledge_points = [
        KnowledgePoint(course_id=1, name="A", mastery=10),
        KnowledgePoint(course_id=1, name="B", mastery=50),
    ]
    assert average_mastery(knowledge_points) == 30
    assert average_mastery([]) is None


def test_course_ui_create_update_and_delete(
    session_factory: sessionmaker[Session],
) -> None:
    service = CourseService(session_factory)
    app = AppTest.from_function(course_test_app, args=(service,)).run()

    app.text_input[0].set_value("UI 测试课程")
    app.selectbox[0].set_value("en")
    app.button[0].click().run()
    courses = service.list_courses()
    assert len(courses) == 1
    assert courses[0].name == "UI 测试课程"
    assert courses[0].language == "en"

    app.text_input[4].set_value("UI 测试课程（已修改）")
    app.button[1].click().run()
    updated = service.get_course(courses[0].id)
    assert updated is not None
    assert updated.name == "UI 测试课程（已修改）"

    app.checkbox[0].check()
    app.button[2].click().run()
    assert service.list_courses() == []


def test_knowledge_ui_create_update_and_delete(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    course_service.create_course("电路基础")
    app = AppTest.from_function(
        knowledge_test_app, args=(course_service, point_service)
    ).run()

    next(widget for widget in app.text_input if widget.label == "知识点名称 *").set_value("叠加定理")
    next(widget for widget in app.text_input if widget.label == "章节").set_value("线性电路定理")
    app.select_slider[0].set_value(5)
    next(button for button in app.button if button.label == "创建知识点").click().run()
    points = point_service.list_knowledge_points()
    assert len(points) == 1
    assert points[0].name == "叠加定理"
    assert points[0].importance == 5

    app.button(key=f"knowledge_open_all_{points[0].id}").click().run()
    next(widget for widget in app.slider if widget.label == "掌握度").set_value(60)
    next(button for button in app.button if button.label == "保存修改").click().run()
    updated = point_service.get_knowledge_point(points[0].id)
    assert updated is not None
    assert updated.mastery == 60

    app.checkbox(key=f"knowledge_delete_confirm_{points[0].id}").check()
    next(button for button in app.button if button.label == "删除知识点").click().run()
    assert point_service.list_knowledge_points() == []


def test_knowledge_ui_shows_dependency_error(
    session_factory: sessionmaker[Session],
) -> None:
    course_service = CourseService(session_factory)
    point_service = KnowledgePointService(session_factory)
    course = course_service.create_course("电路基础")
    point = point_service.create_knowledge_point(course.id, "叠加定理")
    with session_factory() as session:
        session.add(
            Problem(
                course_id=course.id,
                knowledge_point_id=point.id,
                question="依赖保护题目",
            )
        )
        session.commit()

    app = AppTest.from_function(
        knowledge_test_app, args=(course_service, point_service)
    ).run()
    app.button(key=f"knowledge_open_all_{point.id}").click().run()
    app.checkbox(key=f"knowledge_delete_confirm_{point.id}").check()
    next(button for button in app.button if button.label == "删除知识点").click().run()

    assert any("知识点已关联题目" in error.value for error in app.error)
    assert point_service.get_knowledge_point(point.id) is not None
