"""课程管理业务逻辑。"""

from collections.abc import Callable

from sqlalchemy import case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from studyos.core.exceptions import (
    CourseHasDependenciesError,
    CourseNotFoundError,
    ValidationError,
)
from studyos.database.models import Course
from studyos.database.session import SessionLocal


SessionFactory = Callable[[], Session]
ALLOWED_LANGUAGES = frozenset({"zh", "en", "ru", "mixed"})


class _UnsetType:
    """区分“未提供字段”与“明确清空字段”。"""


_UNSET = _UnsetType()


def _normalize_name(value: str) -> str:
    """验证并清理课程名称。"""

    if not isinstance(value, str) or not (normalized := value.strip()):
        raise ValidationError("Course name cannot be empty.")
    return normalized


def _normalize_language(value: str) -> str:
    """验证并标准化课程语言标识。"""

    if not isinstance(value, str):
        raise ValidationError("Language must be one of: zh, en, ru, mixed.")
    normalized = value.strip().lower()
    if normalized not in ALLOWED_LANGUAGES:
        raise ValidationError("Language must be one of: zh, en, ru, mixed.")
    return normalized


def _normalize_optional_text(value: str | None, field_name: str) -> str | None:
    """去除可选文本首尾空格，并将空白文本转为空值。"""

    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field_name} must be text or empty.")
    return value.strip() or None


class CourseService:
    """提供课程创建、查询、修改和安全删除功能。"""

    def __init__(self, session_factory: SessionFactory = SessionLocal) -> None:
        self._session_factory = session_factory

    def create_course(
        self,
        name: str,
        code: str | None = None,
        teacher: str | None = None,
        language: str = "zh",
        semester: str | None = None,
        description: str | None = None,
    ) -> Course:
        """验证输入并创建课程。"""

        course = Course(
            name=_normalize_name(name),
            code=_normalize_optional_text(code, "Course code"),
            teacher=_normalize_optional_text(teacher, "Teacher"),
            language=_normalize_language(language),
            semester=_normalize_optional_text(semester, "Semester"),
            description=_normalize_optional_text(description, "Description"),
        )

        with self._session_factory() as session:
            try:
                session.add(course)
                session.commit()
                session.refresh(course)
            except Exception:
                session.rollback()
                raise
        return course

    def list_courses(self) -> list[Course]:
        """按学期、课程名和 ID 稳定排序返回课程。"""

        statement = select(Course).order_by(
            case((Course.semester.is_(None), 1), else_=0),
            Course.semester.asc(),
            Course.name.asc(),
            Course.id.asc(),
        )
        with self._session_factory() as session:
            return list(session.scalars(statement).all())

    def get_course(self, course_id: int) -> Course | None:
        """根据主键查询课程，不存在时返回空值。"""

        with self._session_factory() as session:
            return session.get(Course, course_id)

    def update_course(
        self,
        course_id: int,
        *,
        name: str | _UnsetType = _UNSET,
        code: str | None | _UnsetType = _UNSET,
        teacher: str | None | _UnsetType = _UNSET,
        language: str | _UnsetType = _UNSET,
        semester: str | None | _UnsetType = _UNSET,
        description: str | None | _UnsetType = _UNSET,
    ) -> Course:
        """只修改调用方明确提供的课程字段。"""

        updates: dict[str, str | None | _UnsetType] = {
            "name": name,
            "code": code,
            "teacher": teacher,
            "language": language,
            "semester": semester,
            "description": description,
        }
        if all(value is _UNSET for value in updates.values()):
            raise ValidationError("No course fields were provided for update.")

        with self._session_factory() as session:
            course = session.get(Course, course_id)
            if course is None:
                raise CourseNotFoundError(course_id)

            try:
                for field_name, value in updates.items():
                    if value is _UNSET:
                        continue
                    if field_name == "name":
                        normalized_value = _normalize_name(value)  # type: ignore[arg-type]
                    elif field_name == "language":
                        normalized_value = _normalize_language(value)  # type: ignore[arg-type]
                    else:
                        normalized_value = _normalize_optional_text(
                            value, field_name.capitalize()  # type: ignore[arg-type]
                        )
                    setattr(course, field_name, normalized_value)

                session.commit()
                session.refresh(course)
            except Exception:
                session.rollback()
                raise
        return course

    def delete_course(self, course_id: int) -> bool:
        """删除无依赖的课程，并将外键失败转换为业务异常。"""

        with self._session_factory() as session:
            course = session.get(Course, course_id)
            if course is None:
                return False

            try:
                session.delete(course)
                session.commit()
            except IntegrityError as error:
                session.rollback()
                raise CourseHasDependenciesError() from error
            except Exception:
                session.rollback()
                raise
        return True
