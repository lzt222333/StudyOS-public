"""错题记录业务逻辑。"""

from collections.abc import Callable

from sqlalchemy import Select, case, select
from sqlalchemy.orm import Session, joinedload

from studyos.core.exceptions import (
    MistakeNotFoundError,
    ProblemNotFoundError,
    ValidationError,
)
from studyos.database.models import Mistake, Problem
from studyos.database.session import SessionLocal


SessionFactory = Callable[[], Session]


class _UnsetType:
    """区分“未提供字段”与“明确清空字段”。"""


_UNSET = _UnsetType()


def _normalize_optional_text(value: str | None, field_name: str) -> str | None:
    """去除可选文本首尾空白，同时保留内部换行和缩进。"""

    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be text or empty.")
    return value.strip() or None


def _validate_review_count(value: int) -> int:
    """验证复习次数是非负整数。"""

    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValidationError("Review count must be a non-negative integer.")
    return value


def _validate_resolved(value: bool) -> bool:
    """验证解决状态是布尔值。"""

    if not isinstance(value, bool):
        raise ValidationError("Resolved must be true or false.")
    return value


def _mistake_statement(mistake_id: int | None = None) -> Select[tuple[Mistake]]:
    """创建预加载题目、课程和知识点的错题查询。"""

    statement = (
        select(Mistake)
        .join(Mistake.problem)
        .options(
            joinedload(Mistake.problem).joinedload(Problem.course),
            joinedload(Mistake.problem).joinedload(Problem.knowledge_point),
            joinedload(Mistake.problem).selectinload(Problem.attachments),
        )
    )
    if mistake_id is not None:
        statement = statement.where(Mistake.id == mistake_id)
    return statement


class MistakeService:
    """提供错题创建、过滤查询、修改、复习和删除功能。"""

    def __init__(self, session_factory: SessionFactory = SessionLocal) -> None:
        self._session_factory = session_factory

    def create_mistake(
        self,
        problem_id: int,
        my_answer: str | None = None,
        correct_answer: str | None | _UnsetType = _UNSET,
        mistake_type: str | None = None,
        mistake_reason: str | None = None,
    ) -> Mistake:
        """为现有题目创建一条独立错题记录。"""

        normalized_my_answer = _normalize_optional_text(my_answer, "My answer")
        normalized_mistake_type = _normalize_optional_text(
            mistake_type, "Mistake type"
        )
        normalized_mistake_reason = _normalize_optional_text(
            mistake_reason, "Mistake reason"
        )

        with self._session_factory() as session:
            problem = session.get(Problem, problem_id)
            if problem is None:
                raise ProblemNotFoundError(problem_id)

            if correct_answer is _UNSET:
                normalized_correct_answer = _normalize_optional_text(
                    problem.answer, "Correct answer"
                )
            else:
                normalized_correct_answer = _normalize_optional_text(
                    correct_answer, "Correct answer"
                )

            mistake = Mistake(
                problem=problem,
                my_answer=normalized_my_answer,
                correct_answer=normalized_correct_answer,
                mistake_type=normalized_mistake_type,
                mistake_reason=normalized_mistake_reason,
            )
            try:
                session.add(mistake)
                session.commit()
                created = session.scalar(_mistake_statement(mistake.id))
            except Exception:
                session.rollback()
                raise

            if created is None:
                raise MistakeNotFoundError(mistake.id)
            return created

    def list_mistakes(
        self,
        course_id: int | None = None,
        knowledge_point_id: int | None = None,
        problem_id: int | None = None,
        mistake_type: str | None = None,
        resolved: bool | None = None,
        search: str | None = None,
    ) -> list[Mistake]:
        """按课程、知识点、题目、类型、状态和关键词组合过滤错题。"""

        normalized_mistake_type = _normalize_optional_text(
            mistake_type, "Mistake type"
        )
        normalized_search = _normalize_optional_text(search, "Search")
        if resolved is not None:
            resolved = _validate_resolved(resolved)

        statement = _mistake_statement()
        if course_id is not None:
            statement = statement.where(Problem.course_id == course_id)
        if knowledge_point_id is not None:
            statement = statement.where(
                Problem.knowledge_point_id == knowledge_point_id
            )
        if problem_id is not None:
            statement = statement.where(Mistake.problem_id == problem_id)
        if normalized_mistake_type is not None:
            statement = statement.where(
                Mistake.mistake_type == normalized_mistake_type
            )
        if resolved is not None:
            statement = statement.where(Mistake.resolved.is_(resolved))
        statement = statement.order_by(
            Mistake.resolved.asc(),
            Problem.course_id.asc(),
            case((Problem.knowledge_point_id.is_(None), 1), else_=0),
            Problem.knowledge_point_id.asc(),
            Mistake.id.asc(),
        )

        with self._session_factory() as session:
            mistakes = list(session.scalars(statement).all())

        if normalized_search is None:
            return mistakes
        search_key = normalized_search.casefold()
        return [
            mistake
            for mistake in mistakes
            if any(
                search_key in (value or "").casefold()
                for value in (
                    mistake.my_answer,
                    mistake.correct_answer,
                    mistake.mistake_reason,
                    mistake.mistake_type,
                    mistake.problem.question,
                )
            )
        ]

    def get_mistake(self, mistake_id: int) -> Mistake | None:
        """根据主键查询错题，不存在时返回空值。"""

        with self._session_factory() as session:
            return session.scalar(_mistake_statement(mistake_id))

    def update_mistake(
        self,
        mistake_id: int,
        *,
        my_answer: str | None | _UnsetType = _UNSET,
        correct_answer: str | None | _UnsetType = _UNSET,
        mistake_type: str | None | _UnsetType = _UNSET,
        mistake_reason: str | None | _UnsetType = _UNSET,
        review_count: int | _UnsetType = _UNSET,
        resolved: bool | _UnsetType = _UNSET,
    ) -> Mistake:
        """只修改调用方明确提供的错题字段，关联题目保持不变。"""

        updates: dict[str, str | int | bool | None | _UnsetType] = {
            "my_answer": my_answer,
            "correct_answer": correct_answer,
            "mistake_type": mistake_type,
            "mistake_reason": mistake_reason,
            "review_count": review_count,
            "resolved": resolved,
        }
        if all(value is _UNSET for value in updates.values()):
            raise ValidationError("No mistake fields were provided for update.")

        with self._session_factory() as session:
            mistake = session.scalar(_mistake_statement(mistake_id))
            if mistake is None:
                raise MistakeNotFoundError(mistake_id)

            try:
                for field_name, value in updates.items():
                    if value is _UNSET:
                        continue
                    if field_name == "review_count":
                        mistake.review_count = _validate_review_count(value)  # type: ignore[arg-type]
                    elif field_name == "resolved":
                        mistake.resolved = _validate_resolved(value)  # type: ignore[arg-type]
                    else:
                        setattr(
                            mistake,
                            field_name,
                            _normalize_optional_text(
                                value, field_name.replace("_", " ").title()  # type: ignore[arg-type]
                            ),
                        )

                session.commit()
                updated = session.scalar(_mistake_statement(mistake_id))
            except Exception:
                session.rollback()
                raise

            if updated is None:
                raise MistakeNotFoundError(mistake_id)
            return updated

    def increment_review_count(self, mistake_id: int) -> Mistake:
        """在 Service 内将错题复习次数增加一次。"""

        with self._session_factory() as session:
            mistake = session.scalar(_mistake_statement(mistake_id))
            if mistake is None:
                raise MistakeNotFoundError(mistake_id)

            try:
                mistake.review_count = _validate_review_count(
                    mistake.review_count + 1
                )
                session.commit()
                updated = session.scalar(_mistake_statement(mistake_id))
            except Exception:
                session.rollback()
                raise

            if updated is None:
                raise MistakeNotFoundError(mistake_id)
            return updated

    def set_resolved(self, mistake_id: int, resolved: bool) -> Mistake:
        """显式标记错题为已解决或未解决。"""

        normalized_resolved = _validate_resolved(resolved)
        return self.update_mistake(mistake_id, resolved=normalized_resolved)

    def delete_mistake(self, mistake_id: int) -> bool:
        """删除错题记录，不影响其关联题目。"""

        with self._session_factory() as session:
            mistake = session.get(Mistake, mistake_id)
            if mistake is None:
                return False

            try:
                session.delete(mistake)
                session.commit()
            except Exception:
                session.rollback()
                raise
        return True
