"""知识点管理业务逻辑。"""

from collections.abc import Callable

from sqlalchemy import Select, case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from studyos.core.exceptions import (
    CourseNotFoundError,
    KnowledgePointHasDependenciesError,
    KnowledgePointNotFoundError,
    ValidationError,
)
from studyos.database.models import Course, KnowledgePoint
from studyos.database.session import SessionLocal


SessionFactory = Callable[[], Session]


class _UnsetType:
    """区分“未提供字段”与“明确清空字段”。"""


_UNSET = _UnsetType()


def _normalize_name(value: str) -> str:
    """验证并清理知识点名称。"""

    if not isinstance(value, str) or not (normalized := value.strip()):
        raise ValidationError("Knowledge point name cannot be empty.")
    return normalized


def _normalize_optional_text(value: str | None, field_name: str) -> str | None:
    """去除可选文本首尾空格，并将空白文本转为空值。"""

    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be text or empty.")
    return value.strip() or None


def _validate_range(value: int, field_name: str, minimum: int, maximum: int) -> int:
    """验证整数是否在指定的闭区间内。"""

    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValidationError(f"{field_name} must be between {minimum} and {maximum}.")
    return value


def _knowledge_point_statement(
    knowledge_point_id: int,
) -> Select[tuple[KnowledgePoint]]:
    """创建带课程预加载的单知识点查询。"""

    return (
        select(KnowledgePoint)
        .options(joinedload(KnowledgePoint.course))
        .where(KnowledgePoint.id == knowledge_point_id)
    )


class KnowledgePointService:
    """提供知识点创建、过滤查询、修改和安全删除功能。"""

    def __init__(self, session_factory: SessionFactory = SessionLocal) -> None:
        self._session_factory = session_factory

    def create_knowledge_point(
        self,
        course_id: int,
        name: str,
        chapter: str | None = None,
        description: str | None = None,
        importance: int = 3,
        mastery: int = 0,
    ) -> KnowledgePoint:
        """验证课程和输入后创建知识点。"""

        normalized_name = _normalize_name(name)
        normalized_chapter = _normalize_optional_text(chapter, "Chapter")
        normalized_description = _normalize_optional_text(description, "Description")
        normalized_importance = _validate_range(importance, "Importance", 1, 5)
        normalized_mastery = _validate_range(mastery, "Mastery", 0, 100)

        with self._session_factory() as session:
            course = session.get(Course, course_id)
            if course is None:
                raise CourseNotFoundError(course_id)

            knowledge_point = KnowledgePoint(
                course=course,
                name=normalized_name,
                chapter=normalized_chapter,
                description=normalized_description,
                importance=normalized_importance,
                mastery=normalized_mastery,
            )
            try:
                session.add(knowledge_point)
                session.commit()
                created = session.scalar(_knowledge_point_statement(knowledge_point.id))
            except Exception:
                session.rollback()
                raise

            if created is None:
                raise KnowledgePointNotFoundError(knowledge_point.id)
            return created

    def list_knowledge_points(
        self,
        course_id: int | None = None,
        chapter: str | None = None,
    ) -> list[KnowledgePoint]:
        """按课程和章节可选过滤，并稳定排序返回知识点。"""

        normalized_chapter = _normalize_optional_text(chapter, "Chapter")
        statement = select(KnowledgePoint).options(joinedload(KnowledgePoint.course))
        if course_id is not None:
            statement = statement.where(KnowledgePoint.course_id == course_id)
        if normalized_chapter is not None:
            statement = statement.where(KnowledgePoint.chapter == normalized_chapter)
        statement = statement.order_by(
            KnowledgePoint.course_id.asc(),
            case((KnowledgePoint.chapter.is_(None), 1), else_=0),
            KnowledgePoint.chapter.asc(),
            KnowledgePoint.name.asc(),
            KnowledgePoint.id.asc(),
        )

        with self._session_factory() as session:
            return list(session.scalars(statement).all())

    def get_knowledge_point(self, knowledge_point_id: int) -> KnowledgePoint | None:
        """根据主键查询知识点，不存在时返回空值。"""

        with self._session_factory() as session:
            return session.scalar(_knowledge_point_statement(knowledge_point_id))

    def update_knowledge_point(
        self,
        knowledge_point_id: int,
        *,
        name: str | _UnsetType = _UNSET,
        chapter: str | None | _UnsetType = _UNSET,
        description: str | None | _UnsetType = _UNSET,
        importance: int | _UnsetType = _UNSET,
        mastery: int | _UnsetType = _UNSET,
    ) -> KnowledgePoint:
        """只修改调用方明确提供的知识点字段。"""

        updates: dict[str, str | int | None | _UnsetType] = {
            "name": name,
            "chapter": chapter,
            "description": description,
            "importance": importance,
            "mastery": mastery,
        }
        if all(value is _UNSET for value in updates.values()):
            raise ValidationError("No knowledge point fields were provided for update.")

        with self._session_factory() as session:
            knowledge_point = session.scalar(_knowledge_point_statement(knowledge_point_id))
            if knowledge_point is None:
                raise KnowledgePointNotFoundError(knowledge_point_id)

            try:
                for field_name, value in updates.items():
                    if value is _UNSET:
                        continue
                    if field_name == "name":
                        normalized_value = _normalize_name(value)  # type: ignore[arg-type]
                    elif field_name in {"chapter", "description"}:
                        normalized_value = _normalize_optional_text(
                            value, field_name.capitalize()  # type: ignore[arg-type]
                        )
                    elif field_name == "importance":
                        normalized_value = _validate_range(
                            value, "Importance", 1, 5  # type: ignore[arg-type]
                        )
                    else:
                        normalized_value = _validate_range(
                            value, "Mastery", 0, 100  # type: ignore[arg-type]
                        )
                    setattr(knowledge_point, field_name, normalized_value)

                session.commit()
                updated = session.scalar(_knowledge_point_statement(knowledge_point_id))
            except Exception:
                session.rollback()
                raise

            if updated is None:
                raise KnowledgePointNotFoundError(knowledge_point_id)
            return updated

    def delete_knowledge_point(self, knowledge_point_id: int) -> bool:
        """删除无题目依赖的知识点，并转换外键异常。"""

        with self._session_factory() as session:
            knowledge_point = session.get(KnowledgePoint, knowledge_point_id)
            if knowledge_point is None:
                return False

            try:
                session.delete(knowledge_point)
                session.commit()
            except IntegrityError as error:
                session.rollback()
                raise KnowledgePointHasDependenciesError() from error
            except Exception:
                session.rollback()
                raise
        return True
