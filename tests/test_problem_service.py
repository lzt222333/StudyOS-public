"""ProblemService 业务功能测试。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.core.exceptions import (
    CourseNotFoundError,
    KnowledgePointCourseMismatchError,
    KnowledgePointNotFoundError,
    ProblemHasDependenciesError,
    ProblemNotFoundError,
    ValidationError,
)
from studyos.database.models import Mistake, Problem
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.problem_service import ProblemService


def create_course(
    session_factory: sessionmaker[Session], name: str = "电路基础"
) -> int:
    """创建测试课程并返回 ID。"""

    return CourseService(session_factory).create_course(name).id


def create_knowledge_point(
    session_factory: sessionmaker[Session], course_id: int, name: str = "叠加定理"
) -> int:
    """创建测试知识点并返回 ID。"""

    return KnowledgePointService(session_factory).create_knowledge_point(
        course_id, name
    ).id


def test_create_problem_with_all_fields_and_preloaded_relations(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    point_id = create_knowledge_point(session_factory, course_id)

    problem = ProblemService(session_factory).create_problem(
        course_id=course_id,
        knowledge_point_id=point_id,
        chapter="线性电路定理",
        question="求端口的戴维南等效电路。",
        answer="U_th = 10 V\nR_th = 5 Ω",
        difficulty=4,
        source="教材 P82",
    )

    assert problem.id is not None
    assert problem.course.name == "电路基础"
    assert problem.knowledge_point is not None
    assert problem.knowledge_point.name == "叠加定理"
    assert problem.chapter == "线性电路定理"
    assert problem.answer == "U_th = 10 V\nR_th = 5 Ω"
    assert problem.difficulty == 4
    assert problem.source == "教材 P82"


def test_create_problem_uses_defaults_and_allows_no_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    problem = ProblemService(session_factory).create_problem(
        create_course(session_factory), "计算等效电阻。"
    )

    assert problem.knowledge_point_id is None
    assert problem.knowledge_point is None
    assert problem.difficulty == 3


def test_create_problem_rejects_missing_course(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(CourseNotFoundError, match="9999"):
        ProblemService(session_factory).create_problem(9999, "题目")


def test_create_problem_rejects_missing_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(KnowledgePointNotFoundError, match="9999"):
        ProblemService(session_factory).create_problem(
            create_course(session_factory), "题目", knowledge_point_id=9999
        )


def test_create_problem_rejects_cross_course_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "程序设计基础")
    second_point_id = create_knowledge_point(
        session_factory, second_course_id, "循环结构"
    )

    with pytest.raises(
        KnowledgePointCourseMismatchError, match="does not belong"
    ):
        ProblemService(session_factory).create_problem(
            first_course_id, "题目", knowledge_point_id=second_point_id
        )


@pytest.mark.parametrize("invalid_question", ["", "   "])
def test_create_problem_rejects_empty_question(
    session_factory: sessionmaker[Session], invalid_question: str
) -> None:
    with pytest.raises(ValidationError, match="question cannot be empty"):
        ProblemService(session_factory).create_problem(
            create_course(session_factory), invalid_question
        )


def test_create_problem_normalizes_optional_whitespace(
    session_factory: sessionmaker[Session],
) -> None:
    problem = ProblemService(session_factory).create_problem(
        create_course(session_factory),
        "  题目正文  ",
        chapter="   ",
        answer="   ",
        source="   ",
    )

    assert problem.question == "题目正文"
    assert problem.chapter is None
    assert problem.answer is None
    assert problem.source is None


@pytest.mark.parametrize("invalid_difficulty", [0, 6, True])
def test_create_problem_rejects_invalid_difficulty(
    session_factory: sessionmaker[Session], invalid_difficulty: int
) -> None:
    with pytest.raises(ValidationError, match="between 1 and 5"):
        ProblemService(session_factory).create_problem(
            create_course(session_factory), "题目", difficulty=invalid_difficulty
        )


@pytest.mark.parametrize(
    "question",
    ["计算电流 I 与电阻 R。", "Найдите эквивалентное сопротивление R."],
)
def test_create_problem_supports_unicode(
    session_factory: sessionmaker[Session], question: str
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), question)
    assert service.get_problem(created.id).question == question  # type: ignore[union-attr]


def test_create_problem_preserves_multiline_and_python_indentation(
    session_factory: sessionmaker[Session],
) -> None:
    question = "求：\n∫₀¹ x² dx\n并说明 Σ 的含义。"
    answer = "def is_prime(number):\n    if number < 2:\n        return False\n    return True"
    problem = ProblemService(session_factory).create_problem(
        create_course(session_factory, "程序设计基础（Python）"),
        f"  {question}  ",
        answer=f"\n{answer}\n",
    )

    assert problem.question == question
    assert problem.answer == answer


def test_list_problems_returns_empty_list(
    session_factory: sessionmaker[Session],
) -> None:
    assert ProblemService(session_factory).list_problems() == []


def test_list_problems_returns_stable_order_and_preloads_relations(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "程序设计")
    point_id = create_knowledge_point(session_factory, first_course_id)
    service = ProblemService(session_factory)
    service.create_problem(first_course_id, "无章节题", difficulty=1)
    service.create_problem(first_course_id, "第二章困难", chapter="第二章", difficulty=5)
    service.create_problem(first_course_id, "第一章普通", chapter="第一章", difficulty=3)
    service.create_problem(
        first_course_id,
        "第一章简单",
        knowledge_point_id=point_id,
        chapter="第一章",
        difficulty=2,
    )
    service.create_problem(second_course_id, "第二课程题", chapter="第一章")

    problems = service.list_problems()

    assert [problem.question for problem in problems] == [
        "第一章简单",
        "第一章普通",
        "第二章困难",
        "无章节题",
        "第二课程题",
    ]
    assert problems[0].course.name == "电路基础"
    assert problems[0].knowledge_point is not None
    assert problems[0].knowledge_point.name == "叠加定理"


def test_list_problems_filters_by_course(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "程序设计")
    service = ProblemService(session_factory)
    service.create_problem(first_course_id, "电路题")
    service.create_problem(second_course_id, "编程题")

    assert [
        problem.question for problem in service.list_problems(first_course_id)
    ] == ["电路题"]


def test_list_problems_filters_by_knowledge_point_and_unassigned(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    point_id = create_knowledge_point(session_factory, course_id)
    service = ProblemService(session_factory)
    service.create_problem(course_id, "有关联", knowledge_point_id=point_id)
    service.create_problem(course_id, "无关联")

    assert [
        problem.question
        for problem in service.list_problems(knowledge_point_id=point_id)
    ] == ["有关联"]
    assert [
        problem.question
        for problem in service.list_problems(unassigned_only=True)
    ] == ["无关联"]


def test_list_problems_filters_by_chapter_and_difficulty(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    service = ProblemService(session_factory)
    service.create_problem(course_id, "目标", chapter="第三章", difficulty=4)
    service.create_problem(course_id, "其他章节", chapter="第二章", difficulty=4)
    service.create_problem(course_id, "其他难度", chapter="第三章", difficulty=2)

    assert [
        problem.question
        for problem in service.list_problems(chapter="  第三章  ", difficulty=4)
    ] == ["目标"]


@pytest.mark.parametrize(
    ("search", "expected"),
    [
        ("SUPERPOSITION", "question match"),
        ("U_th", "answer match"),
        ("P82", "source match"),
        ("叠加", "中文匹配"),
        ("СОПРОТИВЛЕНИЕ", "俄语大小写匹配"),
    ],
)
def test_list_problems_searches_question_answer_and_source(
    session_factory: sessionmaker[Session], search: str, expected: str
) -> None:
    course_id = create_course(session_factory)
    service = ProblemService(session_factory)
    service.create_problem(course_id, "Superposition theorem", source="课堂")
    service.create_problem(course_id, "等效电路", answer="U_th = 5 V")
    service.create_problem(course_id, "教材题", source="教材 P82")
    service.create_problem(course_id, "叠加定理题")
    service.create_problem(course_id, "Найдите сопротивление.")

    found = service.list_problems(search=f"  {search}  ")
    labels = {
        "Superposition theorem": "question match",
        "等效电路": "answer match",
        "教材题": "source match",
        "叠加定理题": "中文匹配",
        "Найдите сопротивление.": "俄语大小写匹配",
    }
    assert [labels[problem.question] for problem in found] == [expected]


def test_list_problems_combines_filters(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    point_id = create_knowledge_point(session_factory, course_id)
    service = ProblemService(session_factory)
    service.create_problem(
        course_id,
        "目标叠加题",
        knowledge_point_id=point_id,
        chapter="第三章",
        difficulty=4,
    )
    service.create_problem(
        course_id,
        "其他叠加题",
        knowledge_point_id=point_id,
        chapter="第三章",
        difficulty=2,
    )

    assert [
        problem.question
        for problem in service.list_problems(
            course_id=course_id,
            knowledge_point_id=point_id,
            chapter="第三章",
            difficulty=4,
            search="叠加",
        )
    ] == ["目标叠加题"]


def test_list_problems_missing_filter_ids_return_empty(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    ProblemService(session_factory).create_problem(course_id, "题目")
    service = ProblemService(session_factory)

    assert service.list_problems(course_id=9999) == []
    assert service.list_problems(knowledge_point_id=9999) == []


def test_get_problem_returns_preloaded_problem(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    point_id = create_knowledge_point(session_factory, course_id)
    service = ProblemService(session_factory)
    created = service.create_problem(course_id, "题目", knowledge_point_id=point_id)

    found = service.get_problem(created.id)

    assert found is not None
    assert found.course.name == "电路基础"
    assert found.knowledge_point is not None
    assert found.knowledge_point.name == "叠加定理"


def test_get_problem_returns_none_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    assert ProblemService(session_factory).get_problem(9999) is None


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("question", "新题目"),
        ("chapter", "第三章"),
        ("answer", "新答案"),
        ("source", "期末考试"),
        ("difficulty", 5),
    ],
)
def test_update_problem_single_field(
    session_factory: sessionmaker[Session], field_name: str, value: str | int
) -> None:
    service = ProblemService(session_factory)
    course_id = create_course(session_factory)
    point_id = create_knowledge_point(session_factory, course_id)
    created = service.create_problem(
        course_id,
        "原题目",
        knowledge_point_id=point_id,
        chapter="第二章",
        answer="原答案",
        difficulty=3,
        source="课后习题",
    )

    updated = service.update_problem(created.id, **{field_name: value})

    assert getattr(updated, field_name) == value
    assert updated.course_id == created.course_id
    assert updated.knowledge_point_id == point_id


@pytest.mark.parametrize("field_name", ["chapter", "answer", "source"])
def test_update_problem_clears_optional_text(
    session_factory: sessionmaker[Session], field_name: str
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(
        create_course(session_factory),
        "题目",
        chapter="章节",
        answer="答案",
        source="来源",
    )

    updated = service.update_problem(created.id, **{field_name: "   "})

    assert getattr(updated, field_name) is None


def test_update_problem_multiple_fields_preserves_others_and_timestamp(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(
        create_course(session_factory),
        "原题目",
        chapter="第二章",
        answer="保留答案",
        difficulty=2,
        source="旧来源",
    )
    previous_updated_at = created.updated_at

    updated = service.update_problem(
        created.id,
        question="  新题目\n第二行  ",
        chapter="  第三章  ",
        difficulty=4,
        source="  新来源  ",
    )

    assert updated.question == "新题目\n第二行"
    assert updated.chapter == "第三章"
    assert updated.answer == "保留答案"
    assert updated.difficulty == 4
    assert updated.source == "新来源"
    assert updated.updated_at > previous_updated_at


def test_update_problem_changes_and_clears_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    course_id = create_course(session_factory)
    first_point_id = create_knowledge_point(session_factory, course_id, "叠加定理")
    second_point_id = create_knowledge_point(session_factory, course_id, "戴维南定理")
    service = ProblemService(session_factory)
    created = service.create_problem(
        course_id, "题目", knowledge_point_id=first_point_id
    )

    changed = service.update_problem(
        created.id, knowledge_point_id=second_point_id
    )
    assert changed.knowledge_point_id == second_point_id
    assert changed.knowledge_point.name == "戴维南定理"  # type: ignore[union-attr]

    cleared = service.update_problem(changed.id, knowledge_point_id=None)
    assert cleared.knowledge_point_id is None
    assert cleared.knowledge_point is None


def test_update_problem_rejects_missing_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), "题目")
    with pytest.raises(KnowledgePointNotFoundError, match="9999"):
        service.update_problem(created.id, knowledge_point_id=9999)


def test_update_problem_rejects_cross_course_knowledge_point(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id = create_course(session_factory, "电路基础")
    second_course_id = create_course(session_factory, "程序设计")
    other_point_id = create_knowledge_point(session_factory, second_course_id)
    service = ProblemService(session_factory)
    created = service.create_problem(first_course_id, "题目")

    with pytest.raises(KnowledgePointCourseMismatchError, match="does not belong"):
        service.update_problem(created.id, knowledge_point_id=other_point_id)


def test_update_problem_rejects_invalid_question_and_difficulty(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), "题目")

    with pytest.raises(ValidationError, match="question cannot be empty"):
        service.update_problem(created.id, question="   ")
    with pytest.raises(ValidationError, match="between 1 and 5"):
        service.update_problem(created.id, difficulty=6)


def test_update_problem_rejects_empty_update(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), "题目")
    with pytest.raises(ValidationError, match="No problem fields"):
        service.update_problem(created.id)


def test_update_problem_raises_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(ProblemNotFoundError, match="9999"):
        ProblemService(session_factory).update_problem(9999, question="题目")


def test_delete_problem_and_missing_problem(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), "题目")

    assert service.delete_problem(created.id) is True
    assert service.get_problem(created.id) is None
    assert service.delete_problem(9999) is False


def test_delete_problem_rejects_mistake_dependency(
    session_factory: sessionmaker[Session],
) -> None:
    service = ProblemService(session_factory)
    created = service.create_problem(create_course(session_factory), "题目")
    with session_factory() as session:
        mistake = Mistake(problem_id=created.id, my_answer="错误答案")
        session.add(mistake)
        session.commit()
        mistake_id = mistake.id

    with pytest.raises(ProblemHasDependenciesError, match="mistake records exist"):
        service.delete_problem(created.id)

    assert service.get_problem(created.id) is not None
    with session_factory() as session:
        assert session.get(Mistake, mistake_id) is not None
