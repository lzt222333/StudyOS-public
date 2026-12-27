"""题库业务逻辑。"""

from collections.abc import Callable
import logging

from sqlalchemy import Select, case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from studyos.core.exceptions import (
    CourseNotFoundError,
    KnowledgePointCourseMismatchError,
    KnowledgePointNotFoundError,
    ProblemHasDependenciesError,
    ProblemNotFoundError,
    ValidationError,
)
from studyos.database.models import Course, KnowledgePoint, Problem
from studyos.database.session import SessionLocal
from studyos.storage.attachment_storage import AttachmentStorage


SessionFactory = Callable[[], Session]
LOGGER = logging.getLogger(__name__)


class _UnsetType:
    """区分“未提供字段”与“明确清空字段”。"""


_UNSET = _UnsetType()


def _normalize_question(value: str) -> str:
    """验证题目正文，并只去除首尾空白。"""

    if not isinstance(value, str) or not (normalized := value.strip()):
        raise ValidationError("Problem question cannot be empty.")
    return normalized


def _normalize_optional_text(value: str | None, field_name: str) -> str | None:
    """只去除可选多行文本首尾空白，保留内部换行和缩进。"""

    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be text or empty.")
    return value.strip() or None


def _validate_difficulty(value: int) -> int:
    """验证难度是否为 1—5 的整数。"""

    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
        raise ValidationError("Difficulty must be between 1 and 5.")
    return value


def _problem_statement(problem_id: int | None = None) -> Select[tuple[Problem]]:
    """创建预加载课程和知识点的题目查询。"""

    statement = select(Problem).options(
        joinedload(Problem.course),
        joinedload(Problem.knowledge_point),
        selectinload(Problem.attachments),
    )
    if problem_id is not None:
        statement = statement.where(Problem.id == problem_id)
    return statement


def _get_valid_knowledge_point(
    session: Session,
    knowledge_point_id: int,
    course_id: int,
) -> KnowledgePoint:
    """查询知识点并验证它属于指定课程。"""

    knowledge_point = session.get(KnowledgePoint, knowledge_point_id)
    if knowledge_point is None:
        raise KnowledgePointNotFoundError(knowledge_point_id)
    if knowledge_point.course_id != course_id:
        raise KnowledgePointCourseMismatchError()
    return knowledge_point


class ProblemService:
    """提供题目创建、过滤查询、修改和安全删除功能。"""

    def __init__(self, session_factory: SessionFactory = SessionLocal,
                 storage: AttachmentStorage | None = None) -> None:
        self._session_factory = session_factory
        self.storage = storage or AttachmentStorage()

    def create_problem(
        self,
        course_id: int,
        question: str,
        knowledge_point_id: int | None = None,
        chapter: str | None = None,
        answer: str | None = None,
        difficulty: int = 3,
        source: str | None = None,
    ) -> Problem:
        """验证课程、可选知识点和题目内容后创建题目。"""

        normalized_question = _normalize_question(question)
        normalized_chapter = _normalize_optional_text(chapter, "Chapter")
        normalized_answer = _normalize_optional_text(answer, "Answer")
        normalized_difficulty = _validate_difficulty(difficulty)
        normalized_source = _normalize_optional_text(source, "Source")

        with self._session_factory() as session:
            course = session.get(Course, course_id)
            if course is None:
                raise CourseNotFoundError(course_id)

            knowledge_point = None
            if knowledge_point_id is not None:
                knowledge_point = _get_valid_knowledge_point(
                    session, knowledge_point_id, course_id
                )

            problem = Problem(
                course=course,
                knowledge_point=knowledge_point,
                chapter=normalized_chapter,
                question=normalized_question,
                answer=normalized_answer,
                difficulty=normalized_difficulty,
                source=normalized_source,
            )
            try:
                session.add(problem)
                session.commit()
                created = session.scalar(_problem_statement(problem.id))
            except Exception:
                session.rollback()
                raise

            if created is None:
                raise ProblemNotFoundError(problem.id)
            return created

    def list_problems(
        self,
        course_id: int | None = None,
        knowledge_point_id: int | None = None,
        chapter: str | None = None,
        difficulty: int | None = None,
        search: str | None = None,
        *,
        unassigned_only: bool = False,
    ) -> list[Problem]:
        """按关联、章节、难度和关键词组合过滤并稳定排序题目。"""

        normalized_chapter = _normalize_optional_text(chapter, "Chapter")
        normalized_search = _normalize_optional_text(search, "Search")
        if difficulty is not None:
            difficulty = _validate_difficulty(difficulty)
        if knowledge_point_id is not None and unassigned_only:
            raise ValidationError(
                "Knowledge point filter and unassigned filter cannot be combined."
            )

        statement = _problem_statement()
        if course_id is not None:
            statement = statement.where(Problem.course_id == course_id)
        if knowledge_point_id is not None:
            statement = statement.where(
                Problem.knowledge_point_id == knowledge_point_id
            )
        elif unassigned_only:
            statement = statement.where(Problem.knowledge_point_id.is_(None))
        if normalized_chapter is not None:
            statement = statement.where(Problem.chapter == normalized_chapter)
        if difficulty is not None:
            statement = statement.where(Problem.difficulty == difficulty)
        statement = statement.order_by(
            Problem.course_id.asc(),
            case((Problem.chapter.is_(None), 1), else_=0),
            Problem.chapter.asc(),
            Problem.difficulty.asc(),
            Problem.id.asc(),
        )

        with self._session_factory() as session:
            problems = list(session.scalars(statement).all())

        if normalized_search is None:
            return problems
        search_key = normalized_search.casefold()
        return [
            problem
            for problem in problems
            if any(
                search_key in (value or "").casefold()
                for value in (problem.question, problem.answer, problem.source)
            )
        ]

    def get_problem(self, problem_id: int) -> Problem | None:
        """根据主键查询题目，不存在时返回空值。"""

        with self._session_factory() as session:
            return session.scalar(_problem_statement(problem_id))

    def update_problem(
        self,
        problem_id: int,
        *,
        question: str | _UnsetType = _UNSET,
        knowledge_point_id: int | None | _UnsetType = _UNSET,
        chapter: str | None | _UnsetType = _UNSET,
        answer: str | None | _UnsetType = _UNSET,
        difficulty: int | _UnsetType = _UNSET,
        source: str | None | _UnsetType = _UNSET,
    ) -> Problem:
        """只修改调用方明确提供的题目字段，所属课程保持不变。"""

        updates: dict[str, str | int | None | _UnsetType] = {
            "question": question,
            "knowledge_point_id": knowledge_point_id,
            "chapter": chapter,
            "answer": answer,
            "difficulty": difficulty,
            "source": source,
        }
        if all(value is _UNSET for value in updates.values()):
            raise ValidationError("No problem fields were provided for update.")

        with self._session_factory() as session:
            problem = session.scalar(_problem_statement(problem_id))
            if problem is None:
                raise ProblemNotFoundError(problem_id)

            try:
                for field_name, value in updates.items():
                    if value is _UNSET:
                        continue
                    if field_name == "question":
                        problem.question = _normalize_question(value)  # type: ignore[arg-type]
                    elif field_name == "knowledge_point_id":
                        problem.knowledge_point = (
                            None
                            if value is None
                            else _get_valid_knowledge_point(
                                session,
                                value,  # type: ignore[arg-type]
                                problem.course_id,
                            )
                        )
                    elif field_name == "difficulty":
                        problem.difficulty = _validate_difficulty(value)  # type: ignore[arg-type]
                    else:
                        setattr(
                            problem,
                            field_name,
                            _normalize_optional_text(
                                value, field_name.capitalize()  # type: ignore[arg-type]
                            ),
                        )

                session.commit()
                updated = session.scalar(_problem_statement(problem_id))
            except Exception:
                session.rollback()
                raise

            if updated is None:
                raise ProblemNotFoundError(problem_id)
            return updated

    def create_and_assign_knowledge_point(
        self, problem_id: int, *, name: str, point_chapter: str | None,
        description: str | None, importance: int,
        use_chapter: bool = False, problem_chapter: str | None = None,
        difficulty: int | None = None,
    ) -> Problem:
        """一次事务中创建主要知识点并更新题目，避免只创建一半。"""
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("Knowledge point name cannot be empty.")
        if type(importance) is not int or not 1 <= importance <= 5:
            raise ValidationError("Importance must be between 1 and 5.")
        if difficulty is not None:
            difficulty = _validate_difficulty(difficulty)
        normalized_point_chapter = _normalize_optional_text(point_chapter, "Chapter")
        normalized_description = _normalize_optional_text(description, "Description")
        normalized_problem_chapter = _normalize_optional_text(problem_chapter, "Chapter")
        with self._session_factory() as session:
            problem = session.scalar(_problem_statement(problem_id))
            if problem is None:
                raise ProblemNotFoundError(problem_id)
            try:
                point = KnowledgePoint(course_id=problem.course_id, name=name.strip(),
                                       chapter=normalized_point_chapter,
                                       description=normalized_description,
                                       importance=importance)
                session.add(point)
                problem.knowledge_point = point
                if use_chapter:
                    problem.chapter = normalized_problem_chapter
                if difficulty is not None:
                    problem.difficulty = difficulty
                session.commit()
                updated = session.scalar(_problem_statement(problem_id))
            except Exception:
                session.rollback()
                raise
            if updated is None:
                raise ProblemNotFoundError(problem_id)
            return updated

    def delete_problem(self, problem_id: int) -> bool:
        """删除无错题记录依赖的题目，并转换外键异常。"""

        with self._session_factory() as session:
            problem = session.scalar(_problem_statement(problem_id))
            if problem is None:
                return False

            attachment_paths = [item.file_path for item in problem.attachments]

            try:
                session.delete(problem)
                session.commit()
            except IntegrityError as error:
                session.rollback()
                raise ProblemHasDependenciesError() from error
            except Exception:
                session.rollback()
                raise
        for path in attachment_paths:
            try:
                self.storage.delete(path)
            except (OSError, ValidationError):
                LOGGER.warning("题目已删除，图片文件清理失败：%s", path, exc_info=True)
        return True
