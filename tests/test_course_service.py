"""CourseService 业务功能测试。"""

from datetime import date

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.core.exceptions import (
    CourseHasDependenciesError,
    CourseNotFoundError,
    ValidationError,
)
from studyos.database.models import KnowledgePoint, Problem, StudySession
from studyos.services.course_service import CourseService


def test_create_course_with_all_fields(session_factory: sessionmaker[Session]) -> None:
    service = CourseService(session_factory)
    course = service.create_course(
        name="电路基础",
        code="EE101",
        teacher="李老师",
        language="mixed",
        semester="2026-Fall",
        description="电路理论入门",
    )

    assert course.id is not None
    assert course.code == "EE101"
    assert course.teacher == "李老师"
    assert course.description == "电路理论入门"


def test_create_course_uses_default_language(session_factory: sessionmaker[Session]) -> None:
    course = CourseService(session_factory).create_course("概率论")
    assert course.language == "zh"


def test_create_course_strips_name(session_factory: sessionmaker[Session]) -> None:
    course = CourseService(session_factory).create_course("  Python  ")
    assert course.name == "Python"


def test_create_course_normalizes_optional_whitespace(
    session_factory: sessionmaker[Session],
) -> None:
    course = CourseService(session_factory).create_course(
        "科技俄语", code="   ", teacher="  伊万老师  ", description="   "
    )
    assert course.code is None
    assert course.teacher == "伊万老师"
    assert course.description is None


@pytest.mark.parametrize("invalid_name", ["", "   "])
def test_create_course_rejects_empty_name(
    session_factory: sessionmaker[Session], invalid_name: str
) -> None:
    with pytest.raises(ValidationError, match="name cannot be empty"):
        CourseService(session_factory).create_course(invalid_name)


def test_create_course_rejects_invalid_language(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(ValidationError, match="zh, en, ru, mixed"):
        CourseService(session_factory).create_course("日语", language="jp")


def test_list_courses_returns_empty_list(session_factory: sessionmaker[Session]) -> None:
    assert CourseService(session_factory).list_courses() == []


def test_list_courses_has_stable_semester_and_name_order(
    session_factory: sessionmaker[Session],
) -> None:
    service = CourseService(session_factory)
    service.create_course("概率论", semester="2026-Fall")
    service.create_course("电路基础", semester="2025-Fall")
    service.create_course("Python", semester="2026-Fall")
    service.create_course("无学期课程")

    assert [course.name for course in service.list_courses()] == [
        "电路基础",
        "Python",
        "概率论",
        "无学期课程",
    ]


def test_get_course_returns_matching_course(session_factory: sessionmaker[Session]) -> None:
    service = CourseService(session_factory)
    created = service.create_course("电路基础")
    found = service.get_course(created.id)

    assert found is not None
    assert found.id == created.id
    assert found.name == "电路基础"


def test_get_course_returns_none_when_missing(session_factory: sessionmaker[Session]) -> None:
    assert CourseService(session_factory).get_course(9999) is None


def test_update_course_changes_one_field_only(
    session_factory: sessionmaker[Session],
) -> None:
    service = CourseService(session_factory)
    created = service.create_course(
        "电路基础", code="EE101", teacher="旧教师", language="zh"
    )
    previous_updated_at = created.updated_at

    updated = service.update_course(created.id, teacher="新教师")

    assert updated.teacher == "新教师"
    assert updated.name == "电路基础"
    assert updated.code == "EE101"
    assert updated.language == "zh"
    assert updated.updated_at > previous_updated_at


def test_update_course_changes_multiple_fields(
    session_factory: sessionmaker[Session],
) -> None:
    service = CourseService(session_factory)
    created = service.create_course("Python", code="CS101", language="en")

    updated = service.update_course(
        created.id,
        name="  Python 程序设计  ",
        code="   ",
        language=" MIXED ",
        semester=" 2026-Fall ",
    )

    assert updated.name == "Python 程序设计"
    assert updated.code is None
    assert updated.language == "mixed"
    assert updated.semester == "2026-Fall"


@pytest.mark.parametrize("invalid_name", ["", "   "])
def test_update_course_rejects_empty_name(
    session_factory: sessionmaker[Session], invalid_name: str
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("概率论")

    with pytest.raises(ValidationError, match="name cannot be empty"):
        service.update_course(course.id, name=invalid_name)


def test_update_course_rejects_invalid_language(
    session_factory: sessionmaker[Session],
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("电路基础")

    with pytest.raises(ValidationError, match="zh, en, ru, mixed"):
        service.update_course(course.id, language="jp")


def test_update_course_raises_when_missing(session_factory: sessionmaker[Session]) -> None:
    with pytest.raises(CourseNotFoundError, match="9999"):
        CourseService(session_factory).update_course(9999, teacher="教师")


def test_update_course_rejects_empty_update(session_factory: sessionmaker[Session]) -> None:
    service = CourseService(session_factory)
    course = service.create_course("电路基础")

    with pytest.raises(ValidationError, match="No course fields"):
        service.update_course(course.id)


def test_delete_course(session_factory: sessionmaker[Session]) -> None:
    service = CourseService(session_factory)
    course = service.create_course("待删除课程")

    assert service.delete_course(course.id) is True
    assert service.get_course(course.id) is None


def test_delete_course_returns_false_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    assert CourseService(session_factory).delete_course(9999) is False


@pytest.mark.parametrize("dependency_type", ["knowledge_point", "problem", "study_session"])
def test_delete_course_rejects_related_study_data(
    session_factory: sessionmaker[Session], dependency_type: str
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("有关联数据的课程")
    with session_factory() as session:
        if dependency_type == "knowledge_point":
            dependency = KnowledgePoint(course_id=course.id, name="知识点")
        elif dependency_type == "problem":
            dependency = Problem(course_id=course.id, question="题目")
        else:
            dependency = StudySession(
                course_id=course.id, date=date(2026, 9, 22), duration_minutes=30
            )
        session.add(dependency)
        session.commit()

    with pytest.raises(CourseHasDependenciesError, match="related study data"):
        service.delete_course(course.id)
    assert service.get_course(course.id) is not None


def test_unicode_course_content_round_trip(session_factory: sessionmaker[Session]) -> None:
    service = CourseService(session_factory)
    created = service.create_course(
        "Основы электрических цепей",
        teacher="Иван Петров",
        language="ru",
        description="俄语电路基础课程",
    )

    found = service.get_course(created.id)
    assert found is not None
    assert found.name == "Основы электрических цепей"
    assert found.teacher == "Иван Петров"
    assert found.description == "俄语电路基础课程"
