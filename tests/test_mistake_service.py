"""MistakeService 业务功能测试。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.core.exceptions import (
    MistakeNotFoundError,
    ProblemNotFoundError,
    ValidationError,
)
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def create_problem(
    session_factory: sessionmaker[Session],
    *,
    course_name: str = "电路基础",
    question: str = "计算支路电流。",
    answer: str | None = "I = 2 A",
    with_knowledge_point: bool = True,
) -> tuple[int, int, int | None]:
    """创建测试课程、可选知识点和题目并返回它们的 ID。"""

    course_id = CourseService(session_factory).create_course(course_name).id
    knowledge_point_id = None
    if with_knowledge_point:
        knowledge_point_id = KnowledgePointService(
            session_factory
        ).create_knowledge_point(course_id, "叠加定理").id
    problem_id = ProblemService(session_factory).create_problem(
        course_id,
        question,
        answer=answer,
        knowledge_point_id=knowledge_point_id,
    ).id
    return course_id, problem_id, knowledge_point_id


def test_create_mistake_with_defaults_and_preloaded_relations(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)

    mistake = MistakeService(session_factory).create_mistake(problem_id)

    assert mistake.id is not None
    assert mistake.my_answer is None
    assert mistake.correct_answer == "I = 2 A"
    assert mistake.mistake_type is None
    assert mistake.mistake_reason is None
    assert mistake.review_count == 0
    assert mistake.resolved is False
    assert mistake.problem.question == "计算支路电流。"
    assert mistake.problem.course.name == "电路基础"
    assert mistake.problem.knowledge_point is not None
    assert mistake.problem.knowledge_point.name == "叠加定理"


def test_create_mistake_rejects_missing_problem(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(ProblemNotFoundError, match="9999"):
        MistakeService(session_factory).create_mistake(9999)


def test_create_mistake_allows_empty_my_answer(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    mistake = MistakeService(session_factory).create_mistake(
        problem_id, my_answer=None
    )
    assert mistake.my_answer is None


def test_create_mistake_copies_problem_answer_as_snapshot(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory, answer="原正确答案")
    mistake_service = MistakeService(session_factory)

    mistake = mistake_service.create_mistake(problem_id)
    ProblemService(session_factory).update_problem(problem_id, answer="新正确答案")

    found = mistake_service.get_mistake(mistake.id)
    assert found is not None
    assert found.correct_answer == "原正确答案"


def test_create_mistake_explicit_correct_answer_overrides_default(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory, answer="题库答案")
    mistake = MistakeService(session_factory).create_mistake(
        problem_id, correct_answer="本次标准答案"
    )
    assert mistake.correct_answer == "本次标准答案"


def test_create_mistake_explicit_none_does_not_copy_problem_answer(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory, answer="题库答案")
    mistake = MistakeService(session_factory).create_mistake(
        problem_id, correct_answer=None
    )
    assert mistake.correct_answer is None


def test_create_mistake_handles_problem_without_answer(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory, answer=None)
    mistake = MistakeService(session_factory).create_mistake(problem_id)
    assert mistake.correct_answer is None


def test_create_mistake_normalizes_blank_optional_text(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    mistake = MistakeService(session_factory).create_mistake(
        problem_id,
        my_answer="   ",
        correct_answer=" \n ",
        mistake_type="   ",
        mistake_reason="\t",
    )
    assert mistake.my_answer is None
    assert mistake.correct_answer is None
    assert mistake.mistake_type is None
    assert mistake.mistake_reason is None


@pytest.mark.parametrize(
    ("my_answer", "mistake_reason"),
    [
        ("电流源置零后短路", "把电流源置零的规则记反了。"),
        ("Ток равен 3 А", "Неверно выбрано направление тока."),
    ],
)
def test_create_mistake_supports_chinese_and_russian(
    session_factory: sessionmaker[Session],
    my_answer: str,
    mistake_reason: str,
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    mistake = MistakeService(session_factory).create_mistake(
        problem_id, my_answer=my_answer, mistake_reason=mistake_reason
    )
    assert mistake.my_answer == my_answer
    assert mistake.mistake_reason == mistake_reason


def test_create_mistake_preserves_math_and_python_indentation(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(
        session_factory, course_name="程序设计基础（Python）"
    )
    my_answer = "推导：\nΣ I = 0\n∫₀¹ x² dx = 1/2"
    reason = "def solve(value):\n    if value > 0:\n        return value\n    return 0"
    mistake = MistakeService(session_factory).create_mistake(
        problem_id,
        my_answer=f"\n{my_answer}\n",
        mistake_reason=f"\n{reason}\n",
    )
    assert mistake.my_answer == my_answer
    assert mistake.mistake_reason == reason


def test_same_problem_can_have_multiple_mistakes(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    first = service.create_mistake(problem_id, mistake_type="计算错误")
    second = service.create_mistake(problem_id, mistake_type="粗心")
    assert first.id != second.id
    assert [item.problem_id for item in service.list_mistakes()] == [
        problem_id,
        problem_id,
    ]


def test_list_mistakes_returns_empty_list(
    session_factory: sessionmaker[Session],
) -> None:
    assert MistakeService(session_factory).list_mistakes() == []


def test_list_mistakes_filters_and_stably_orders_records(
    session_factory: sessionmaker[Session],
) -> None:
    first_course_id, first_problem_id, first_point_id = create_problem(
        session_factory, question="叠加题"
    )
    second_course_id, second_problem_id, _ = create_problem(
        session_factory,
        course_name="程序设计",
        question="Python 循环题",
        answer="for item in values:\n    print(item)",
        with_knowledge_point=False,
    )
    service = MistakeService(session_factory)
    first = service.create_mistake(
        first_problem_id,
        my_answer="电压是 2V",
        mistake_type="计算错误",
        mistake_reason="符号抄错",
    )
    second = service.create_mistake(
        second_problem_id,
        my_answer="while True",
        mistake_type="概念错误",
        mistake_reason="循环条件错误",
    )
    resolved = service.create_mistake(
        first_problem_id, mistake_type="粗心", mistake_reason="漏写单位"
    )
    service.set_resolved(resolved.id, True)

    assert [item.id for item in service.list_mistakes()] == [
        first.id,
        second.id,
        resolved.id,
    ]
    assert [item.id for item in service.list_mistakes(course_id=first_course_id)] == [
        first.id,
        resolved.id,
    ]
    assert [
        item.id
        for item in service.list_mistakes(knowledge_point_id=first_point_id)
    ] == [first.id, resolved.id]
    assert [item.id for item in service.list_mistakes(problem_id=second_problem_id)] == [
        second.id
    ]
    assert [item.id for item in service.list_mistakes(mistake_type="计算错误")] == [
        first.id
    ]
    assert [item.id for item in service.list_mistakes(resolved=False)] == [
        first.id,
        second.id,
    ]
    assert [item.id for item in service.list_mistakes(resolved=True)] == [resolved.id]
    assert service.list_mistakes(course_id=9999) == []
    assert second_course_id != first_course_id
    assert second.problem.knowledge_point is None


@pytest.mark.parametrize(
    "search",
    ["2V", "I = 2 A", "符号抄错", "计算错误", "叠加题"],
)
def test_list_mistakes_searches_text_and_problem_question(
    session_factory: sessionmaker[Session], search: str
) -> None:
    _, problem_id, _ = create_problem(session_factory, question="叠加题")
    service = MistakeService(session_factory)
    expected = service.create_mistake(
        problem_id,
        my_answer="电压是 2V",
        mistake_type="计算错误",
        mistake_reason="符号抄错",
    )
    found = service.list_mistakes(search=f"  {search}  ")
    assert [item.id for item in found] == [expected.id]


def test_list_mistakes_combines_filters(
    session_factory: sessionmaker[Session],
) -> None:
    course_id, problem_id, point_id = create_problem(session_factory)
    service = MistakeService(session_factory)
    target = service.create_mistake(
        problem_id, mistake_type="计算错误", mistake_reason="单位错误"
    )
    service.create_mistake(problem_id, mistake_type="概念错误")
    found = service.list_mistakes(
        course_id=course_id,
        knowledge_point_id=point_id,
        problem_id=problem_id,
        mistake_type="计算错误",
        resolved=False,
        search="单位",
    )
    assert [item.id for item in found] == [target.id]


def test_get_mistake_returns_preloaded_relations_after_session_closes(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    created = service.create_mistake(problem_id)

    found = service.get_mistake(created.id)

    assert found is not None
    assert found.problem.question == "计算支路电流。"
    assert found.problem.course.name == "电路基础"
    assert found.problem.knowledge_point is not None
    assert found.problem.knowledge_point.name == "叠加定理"


def test_get_mistake_returns_none_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    assert MistakeService(session_factory).get_mistake(9999) is None


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("my_answer", "新错误答案"),
        ("correct_answer", "新正确答案"),
        ("mistake_type", "推导错误"),
        ("mistake_reason", "漏掉了负号"),
        ("review_count", 3),
        ("resolved", True),
    ],
)
def test_update_mistake_single_field(
    session_factory: sessionmaker[Session],
    field_name: str,
    value: str | int | bool,
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    created = service.create_mistake(
        problem_id,
        my_answer="原错误答案",
        correct_answer="原正确答案",
        mistake_type="计算错误",
        mistake_reason="原原因",
    )

    updated = service.update_mistake(created.id, **{field_name: value})

    assert getattr(updated, field_name) == value
    assert updated.problem_id == problem_id


@pytest.mark.parametrize(
    "field_name", ["my_answer", "correct_answer", "mistake_type", "mistake_reason"]
)
def test_update_mistake_clears_optional_text(
    session_factory: sessionmaker[Session], field_name: str
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    created = service.create_mistake(
        problem_id,
        my_answer="错误答案",
        correct_answer="正确答案",
        mistake_type="计算错误",
        mistake_reason="原因",
    )
    updated = service.update_mistake(created.id, **{field_name: "   "})
    assert getattr(updated, field_name) is None


def test_update_mistake_multiple_fields_preserves_others_and_timestamp(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    created = service.create_mistake(
        problem_id,
        my_answer="原错误答案",
        correct_answer="保留正确答案",
        mistake_type="粗心",
        mistake_reason="原原因",
    )
    previous_updated_at = created.updated_at

    updated = service.update_mistake(
        created.id,
        my_answer="  新错误答案\n第二行  ",
        mistake_type="计算错误",
        mistake_reason="  符号错误  ",
        review_count=2,
        resolved=True,
    )

    assert updated.my_answer == "新错误答案\n第二行"
    assert updated.correct_answer == "保留正确答案"
    assert updated.mistake_type == "计算错误"
    assert updated.mistake_reason == "符号错误"
    assert updated.review_count == 2
    assert updated.resolved is True
    assert updated.updated_at > previous_updated_at


def test_update_mistake_rejects_empty_update(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    mistake = service.create_mistake(problem_id)
    with pytest.raises(ValidationError, match="No mistake fields"):
        service.update_mistake(mistake.id)


def test_update_mistake_rejects_negative_review_count(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    mistake = service.create_mistake(problem_id)
    with pytest.raises(ValidationError, match="non-negative"):
        service.update_mistake(mistake.id, review_count=-1)


def test_update_mistake_raises_when_missing(
    session_factory: sessionmaker[Session],
) -> None:
    with pytest.raises(MistakeNotFoundError, match="9999"):
        MistakeService(session_factory).update_mistake(9999, resolved=True)


def test_increment_review_count_twice_and_rejects_missing_id(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    mistake = service.create_mistake(problem_id)
    assert service.increment_review_count(mistake.id).review_count == 1
    assert service.increment_review_count(mistake.id).review_count == 2
    with pytest.raises(MistakeNotFoundError, match="9999"):
        service.increment_review_count(9999)


def test_set_resolved_in_both_directions(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    mistake = service.create_mistake(problem_id)
    assert service.set_resolved(mistake.id, True).resolved is True
    assert service.set_resolved(mistake.id, False).resolved is False


def test_delete_mistake_preserves_problem_and_missing_returns_false(
    session_factory: sessionmaker[Session],
) -> None:
    _, problem_id, _ = create_problem(session_factory)
    service = MistakeService(session_factory)
    mistake = service.create_mistake(problem_id)

    assert service.delete_mistake(mistake.id) is True
    assert service.get_mistake(mistake.id) is None
    assert ProblemService(session_factory).get_problem(problem_id) is not None
    assert service.delete_mistake(9999) is False
