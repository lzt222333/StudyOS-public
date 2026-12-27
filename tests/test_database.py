"""核心数据库模型与约束测试。"""

from datetime import date

import pytest
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from studyos.database.models import Course, KnowledgePoint, Mistake, Problem, StudySession
from studyos.database.session import init_database


def add_course(session: Session, name: str = "电路基础") -> Course:
    """创建并持久化测试课程。"""

    course = Course(name=name)
    session.add(course)
    session.flush()
    return course


def test_database_can_initialize(database_engine: Engine) -> None:
    table_names = set(inspect(database_engine).get_table_names())
    assert table_names == {
        "courses",
        "knowledge_points",
        "problems",
        "problem_attachments",
        "mistakes",
        "study_sessions",
        "learner_profiles",
        "course_memories",
        "knowledge_point_memories",
        "learning_episodes",
        "conversations",
        "conversation_messages",
        "conversation_message_attachments",
        "conversation_insights",
    }


def test_create_course_with_default_language(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session)
        session.commit()

        assert course.id is not None
        assert course.language == "zh"
        assert course.created_at is not None
        assert course.updated_at is not None


def test_create_knowledge_point_and_link_course(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session)
        knowledge_point = KnowledgePoint(course=course, name="戴维南定理")
        session.add(knowledge_point)
        session.commit()

        assert knowledge_point.course is course
        assert knowledge_point in course.knowledge_points
        assert knowledge_point.importance == 3
        assert knowledge_point.mastery == 0


def test_create_problem_with_optional_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        course = add_course(session)
        knowledge_point = KnowledgePoint(course=course, name="基尔霍夫电压定律")
        problem = Problem(
            course=course,
            knowledge_point=knowledge_point,
            question="求回路中未知电压。",
        )
        session.add(problem)
        session.commit()

        assert problem.course is course
        assert problem.knowledge_point is knowledge_point
        assert problem.difficulty == 3


def test_create_problem_without_knowledge_point(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session)
        problem = Problem(course=course, question="计算等效电阻。")
        session.add(problem)
        session.commit()

        assert problem.knowledge_point_id is None


def test_create_mistake_and_link_problem(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session)
        problem = Problem(course=course, question="计算支路电流。")
        mistake = Mistake(problem=problem, my_answer="2 A", correct_answer="3 A")
        session.add(mistake)
        session.commit()

        assert mistake.problem is problem
        assert mistake.review_count == 0
        assert mistake.resolved is False


def test_create_study_session(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session, "Python")
        study_session = StudySession(
            course=course,
            date=date(2026, 9, 22),
            duration_minutes=45,
            topic="SQLAlchemy 基础",
        )
        session.add(study_session)
        session.commit()

        assert study_session.course is course
        assert study_session.duration_minutes == 45
        assert study_session.created_at is not None


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("importance", 0),
        ("importance", 6),
        ("mastery", -1),
        ("mastery", 101),
    ],
)
def test_knowledge_point_ranges_are_enforced(
    session_factory: sessionmaker[Session], field_name: str, invalid_value: int
) -> None:
    with session_factory() as session:
        course = add_course(session)
        values = {"course": course, "name": "受限知识点", field_name: invalid_value}
        session.add(KnowledgePoint(**values))

        with pytest.raises(IntegrityError):
            session.commit()


@pytest.mark.parametrize("invalid_difficulty", [0, 6])
def test_problem_difficulty_range_is_enforced(
    session_factory: sessionmaker[Session], invalid_difficulty: int
) -> None:
    with session_factory() as session:
        course = add_course(session)
        session.add(
            Problem(course=course, question="越界难度测试", difficulty=invalid_difficulty)
        )

        with pytest.raises(IntegrityError):
            session.commit()


def test_negative_study_duration_is_rejected(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        course = add_course(session)
        session.add(
            StudySession(course=course, date=date.today(), duration_minutes=-1)
        )

        with pytest.raises(IntegrityError):
            session.commit()


def test_required_course_name_is_enforced(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        session.add(Course(name=None))  # type: ignore[arg-type]

        with pytest.raises(IntegrityError):
            session.commit()


def test_foreign_key_is_enforced(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        session.add(Problem(course_id=9999, question="孤立题目"))

        with pytest.raises(IntegrityError):
            session.commit()


def test_parent_delete_does_not_cascade_to_children(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        course = add_course(session)
        session.add(KnowledgePoint(course=course, name="需要保留的知识点"))
        session.commit()

        session.delete(course)
        with pytest.raises(IntegrityError):
            session.commit()


def test_initialization_is_idempotent(database_engine: Engine) -> None:
    init_database(database_engine)
    init_database(database_engine)

    assert len(inspect(database_engine).get_table_names()) == 14
