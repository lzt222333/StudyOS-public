"""KnowledgePointService 业务功能测试。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.core.exceptions import (
    CourseNotFoundError,
    KnowledgePointHasDependenciesError,
    KnowledgePointNotFoundError,
    ValidationError,
)
from studyos.database.models import KnowledgePoint, Problem
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService


def create_course(
    session_factory: sessionmaker[Session], name: str = "电路基础"
) -> int:
    """创建测试课程并返回 ID。"""

    return CourseService(session_factory).create_course(name).id


def test_create_knowledge_point(session_factory: sessionmaker[Session]) -> None:
    course_id = create_course(session_factory)
    knowledge_point = KnowledgePointService(session_factory).create_knowledge_point(
        course_id=course_id,
        name="叠加定理",
        chapter="线性电路定理",
        description="线性电路的基本定理",
        importance=5,
        mastery=20,
    )

    assert knowledge_point.id is not None
    assert knowledge_point.course_id == course_id
    assert knowledge_point.course.name == "电路基础"
    assert knowledge_point.chapter == "线性电路定理"
    assert knowledge_point.description == "线性电路的基本定理"
    assert knowledge_point.importance == 5
    assert knowledge_point.mastery == 20
    assert knowledge_point.last_review is None


def test_create_knowledge_point_uses_defaults(
    session_factory: sessionmaker[Session],
) -> None:
    knowledge_point = KnowledgePointService(session_factory).create_knowledge_point(
        create_course(session_factory), "戴维南定理"
    )
    assert knowledge_point.importance == 3
    assert knowledge_point.mastery == 0


def test_create_knowledge_point_rejects_missing_course(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(CourseNotFoundError, match="9999"):
        KnowledgePointService(session_factory).create_knowledge_point(9999, "叠加定理")


@pytest.mark.parametrize("invalid_name", ["", "   "])
def test_create_knowledge_point_rejects_empty_name(
    session_factory: sessionmaker[Session], invalid_name: str
) -> None:
    course_id = create_course(session_factory)
    with pytest.raises(ValidationError, match="name cannot be empty"):
        KnowledgePointService(session_factory).create_knowledge_point(
            course_id, invalid_name
        )


def test_create_knowledge_point_normalizes_optional_whitespace(
    session_factory: sessionmaker[Session],
) -> None:
    knowledge_point = KnowledgePointService(session_factory).create_knowledge_point(
        create_course(session_factory),
        "  节点电压法  ",
        chapter="   ",
        description="   ",
    )
    assert knowledge_point.name == "节点电压法"
    assert knowledge_point.chapter is None
    assert knowledge_point.description is None


@pytest.mark.parametrize("invalid_importance", [0, 6])
def test_create_knowledge_point_rejects_invalid_importance(
    session_factory: sessionmaker[Session], invalid_importance: int
) -> None:
    with pytest.raises(ValidationError, match="Importance must be between 1 and 5"):
        KnowledgePointService(session_factory).create_knowledge_point(
            create_course(session_factory), "知识点", importance=invalid_importance
        )


@pytest.mark.parametrize("invalid_mastery", [-1, 101])
def test_create_knowledge_point_rejects_invalid_mastery(
    session_factory: sessionmaker[Session], invalid_mastery: int
) -> None:
    with pytest.raises(ValidationError, match="Mastery must be between 0 and 100"):
        KnowledgePointService(session_factory).create_knowledge_point(
            create_course(session_factory), "知识点", mastery=invalid_mastery
        )


@pytest.mark.parametrize("name", ["戴维南定理", "Теорема Тевенина"])
def test_create_knowledge_point_supports_unicode(
    session_factory: sessionmaker[Session], name: str
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), name)
    found = service.get_knowledge_point(created.id)
    assert found is not None
    assert found.name == name


def test_list_knowledge_points_returns_empty_list(
    session_factory: sessionmaker[Session],
) -> None:
    assert KnowledgePointService(session_factory).list_knowledge_points() == []


def test_list_knowledge_points_returns_all_with_stable_order(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "模拟电子技术")
    service = KnowledgePointService(session_factory)
    service.create_knowledge_point(first_course_id, "无章节")
    service.create_knowledge_point(first_course_id, "戴维南定理", chapter="第二章")
    service.create_knowledge_point(first_course_id, "叠加定理", chapter="第二章")
    service.create_knowledge_point(first_course_id, "欧姆定律", chapter="第一章")
    service.create_knowledge_point(second_course_id, "放大电路", chapter="第一章")

    assert [point.name for point in service.list_knowledge_points()] == [
        "欧姆定律",
        "叠加定理",
        "戴维南定理",
        "无章节",
        "放大电路",
    ]


def test_list_knowledge_points_filters_by_course(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "模拟电子技术")
    service = KnowledgePointService(session_factory)
    service.create_knowledge_point(first_course_id, "叠加定理")
    service.create_knowledge_point(second_course_id, "放大电路")

    results = service.list_knowledge_points(course_id=first_course_id)
    assert [point.name for point in results] == ["叠加定理"]
    assert results[0].course.name == "电路基础"


def test_list_knowledge_points_filters_by_chapter(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    service = KnowledgePointService(session_factory)
    service.create_knowledge_point(course_id, "叠加定理", chapter="第三章")
    service.create_knowledge_point(course_id, "节点电压法", chapter="第二章")

    assert [
        point.name for point in service.list_knowledge_points(chapter="  第三章  ")
    ] == ["叠加定理"]


def test_list_knowledge_points_filters_by_course_and_chapter(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "模拟电子技术")
    service = KnowledgePointService(session_factory)
    service.create_knowledge_point(first_course_id, "叠加定理", chapter="第三章")
    service.create_knowledge_point(first_course_id, "节点电压法", chapter="第二章")
    service.create_knowledge_point(second_course_id, "放大电路", chapter="第三章")

    assert [
        point.name
        for point in service.list_knowledge_points(
            course_id=first_course_id, chapter="第三章"
        )
    ] == ["叠加定理"]


def test_get_knowledge_point(session_factory: sessionmaker[Session]) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "叠加定理")
    found = service.get_knowledge_point(created.id)
    assert found is not None
    assert found.id == created.id
    assert found.course.name == "电路基础"


def test_get_knowledge_point_returns_none_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    assert KnowledgePointService(session_factory).get_knowledge_point(9999) is None


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("name", "线性电路叠加定理"),
        ("chapter", "第三章"),
        ("description", "新描述"),
        ("importance", 5),
        ("mastery", 75),
    ],
)
def test_update_knowledge_point_single_field(
    session_factory: sessionmaker[Session], field_name: str, value: str | int
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(
        create_course(session_factory),
        "叠加定理",
        chapter="第二章",
        description="旧描述",
        importance=3,
        mastery=10,
    )
    original_course_id = created.course_id
    original_last_review = created.last_review

    updated = service.update_knowledge_point(created.id, **{field_name: value})

    assert getattr(updated, field_name) == value
    assert updated.course_id == original_course_id
    assert updated.last_review == original_last_review


def test_update_knowledge_point_clears_chapter(
    session_factory: sessionmaker[Session],
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(
        create_course(session_factory), "叠加定理", chapter="第三章"
    )
    assert service.update_knowledge_point(created.id, chapter="   ").chapter is None


def test_update_knowledge_point_multiple_fields_and_timestamp(
    session_factory: sessionmaker[Session],
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(
        create_course(session_factory),
        "叠加定理",
        chapter="第二章",
        description="保留描述",
        importance=3,
        mastery=0,
    )
    previous_updated_at = created.updated_at

    updated = service.update_knowledge_point(
        created.id,
        name="  线性电路叠加定理  ",
        chapter="  第三章  ",
        importance=5,
        mastery=50,
    )

    assert updated.name == "线性电路叠加定理"
    assert updated.chapter == "第三章"
    assert updated.importance == 5
    assert updated.mastery == 50
    assert updated.description == "保留描述"
    assert updated.updated_at > previous_updated_at


@pytest.mark.parametrize("invalid_importance", [0, 6])
def test_update_knowledge_point_rejects_invalid_importance(
    session_factory: sessionmaker[Session], invalid_importance: int
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "叠加定理")
    with pytest.raises(ValidationError, match="Importance must be between 1 and 5"):
        service.update_knowledge_point(created.id, importance=invalid_importance)


@pytest.mark.parametrize("invalid_mastery", [-1, 101])
def test_update_knowledge_point_rejects_invalid_mastery(
    session_factory: sessionmaker[Session], invalid_mastery: int
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "叠加定理")
    with pytest.raises(ValidationError, match="Mastery must be between 0 and 100"):
        service.update_knowledge_point(created.id, mastery=invalid_mastery)


def test_update_knowledge_point_rejects_empty_name(
    session_factory: sessionmaker[Session],
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "叠加定理")
    with pytest.raises(ValidationError, match="name cannot be empty"):
        service.update_knowledge_point(created.id, name="   ")


def test_update_knowledge_point_raises_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(KnowledgePointNotFoundError, match="9999"):
        KnowledgePointService(session_factory).update_knowledge_point(9999, mastery=10)


def test_update_knowledge_point_rejects_empty_update(
    session_factory: sessionmaker[Session],
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "叠加定理")
    with pytest.raises(ValidationError, match="No knowledge point fields"):
        service.update_knowledge_point(created.id)


def test_delete_knowledge_point(session_factory: sessionmaker[Session]) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "待删除知识点")
    assert service.delete_knowledge_point(created.id) is True
    assert service.get_knowledge_point(created.id) is None


def test_delete_knowledge_point_returns_false_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    assert KnowledgePointService(session_factory).delete_knowledge_point(9999) is False


def test_delete_knowledge_point_rejects_problem_dependency(
    session_factory: sessionmaker[Session],
) -> None:
    service = KnowledgePointService(session_factory)
    created = service.create_knowledge_point(create_course(session_factory), "被引用知识点")
    with session_factory() as session:
        problem = Problem(
            course_id=created.course_id,
            knowledge_point_id=created.id,
            question="依赖保护题目",
        )
        session.add(problem)
        session.commit()
        problem_id = problem.id

    with pytest.raises(KnowledgePointHasDependenciesError, match="related problems"):
        service.delete_knowledge_point(created.id)

    with session_factory() as session:
        assert session.get(KnowledgePoint, created.id) is not None
        preserved_problem = session.get(Problem, problem_id)
        assert preserved_problem is not None
        assert preserved_problem.knowledge_point_id == created.id
