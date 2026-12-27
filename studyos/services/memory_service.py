"""Learner Memory 的唯一写入边界，验证关联与文本规模。"""

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from studyos.core.exceptions import (
    CourseNotFoundError, KnowledgePointNotFoundError, MistakeNotFoundError,
    ProblemNotFoundError, ValidationError,
)
from studyos.database.models import (
    Course, CourseMemory, KnowledgePoint, KnowledgePointMemory, LearnerProfile,
    LearningEpisode, Mistake, Problem, utc_now,
)
from studyos.database.session import SessionLocal


SessionFactory = Callable[[], Session]
_UNSET = object()
PROFILE_FIELDS = ("summary", "learning_preferences", "language_preferences", "teaching_context", "notes")
COURSE_FIELDS = ("summary", "stable_understandings", "recurring_confusions",
                 "effective_explanations", "open_questions", "notes")
POINT_FIELDS = ("understood", "confusions", "effective_explanations", "open_questions", "notes")
EPISODE_FIELDS = ("title", "summary", "learner_state", "effective_explanation",
                  "unresolved_questions", "source", "external_id")


def _text(value: str | None, field: str, *, required: bool = False, limit: int = 8000) -> str | None:
    """拒绝非文本或过长内容；事件使用更严格的长度限制。"""
    if value is None:
        if required:
            raise ValidationError(f"{field} 不能为空。")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本。")
    normalized = value.strip() or None
    if required and normalized is None:
        raise ValidationError(f"{field} 不能为空。")
    if normalized and len(normalized) > limit:
        raise ValidationError(f"{field} 超过 {limit} 字符。")
    return normalized


def _apply_text_fields(record, values: dict[str, str | None], allowed: tuple[str, ...],
                       *, episode: bool = False) -> None:
    for field, value in values.items():
        if field not in allowed:
            raise ValidationError(f"不允许修改字段：{field}")
        limit = 200 if field in {"title", "external_id"} else 100 if field == "source" else 1200 if episode else 8000
        setattr(record, field, _text(value, field,
                                     required=episode and field in {"title", "summary", "source"},
                                     limit=limit))


class MemoryService:
    """画像、课程/知识点记忆与学习事件的查询和确认写入。"""

    def __init__(self, session_factory: SessionFactory = SessionLocal) -> None:
        self._session_factory = session_factory

    def get_learner_profile(self) -> LearnerProfile | None:
        with self._session_factory() as session:
            return session.get(LearnerProfile, 1)

    def upsert_learner_profile(self, **fields: str | None) -> LearnerProfile:
        with self._session_factory() as session:
            profile = session.get(LearnerProfile, 1)
            if profile is None:
                profile = LearnerProfile(id=1)
                session.add(profile)
            _apply_text_fields(profile, fields, PROFILE_FIELDS)
            session.commit()
            session.refresh(profile)
            return profile

    def get_course_memory(self, course_id: int) -> CourseMemory | None:
        with self._session_factory() as session:
            return session.scalar(select(CourseMemory).where(CourseMemory.course_id == course_id))

    def upsert_course_memory(self, course_id: int, **fields: str | None) -> CourseMemory:
        with self._session_factory() as session:
            if session.get(Course, course_id) is None:
                raise CourseNotFoundError(course_id)
            memory = session.scalar(select(CourseMemory).where(CourseMemory.course_id == course_id))
            if memory is None:
                memory = CourseMemory(course_id=course_id)
                session.add(memory)
            _apply_text_fields(memory, fields, COURSE_FIELDS)
            session.commit()
            session.refresh(memory)
            return memory

    def get_knowledge_point_memory(self, knowledge_point_id: int) -> KnowledgePointMemory | None:
        with self._session_factory() as session:
            return session.scalar(select(KnowledgePointMemory).where(
                KnowledgePointMemory.knowledge_point_id == knowledge_point_id))

    def list_course_knowledge_point_memories(self, course_id: int,
                                             limit: int = 1) -> list[KnowledgePointMemory]:
        """课程问答只读取少量已有知识点记忆。"""
        if type(limit) is not int or not 1 <= limit <= 10:
            raise ValidationError("知识点记忆列表上限无效。")
        statement = (select(KnowledgePointMemory)
                     .join(KnowledgePoint,
                           KnowledgePointMemory.knowledge_point_id == KnowledgePoint.id)
                     .where(KnowledgePoint.course_id == course_id)
                     .order_by(KnowledgePointMemory.updated_at.desc(),
                               KnowledgePointMemory.id.desc())
                     .limit(limit))
        with self._session_factory() as session:
            return list(session.scalars(statement).all())

    def upsert_knowledge_point_memory(self, knowledge_point_id: int,
                                      **fields: str | None) -> KnowledgePointMemory:
        with self._session_factory() as session:
            if session.get(KnowledgePoint, knowledge_point_id) is None:
                raise KnowledgePointNotFoundError(knowledge_point_id)
            memory = session.scalar(select(KnowledgePointMemory).where(
                KnowledgePointMemory.knowledge_point_id == knowledge_point_id))
            if memory is None:
                memory = KnowledgePointMemory(knowledge_point_id=knowledge_point_id)
                session.add(memory)
            _apply_text_fields(memory, fields, POINT_FIELDS)
            session.commit()
            session.refresh(memory)
            return memory

    @staticmethod
    def _validate_links(session: Session, course_id: int, knowledge_point_id: int | None,
                        problem_id: int | None, mistake_id: int | None) -> None:
        """所有可选关联均须存在、同课程且相互一致。"""
        if type(course_id) is not int or any(
            value is not None and type(value) is not int
            for value in (knowledge_point_id, problem_id, mistake_id)
        ):
            raise ValidationError("学习事件关联 ID 无效。")
        if session.get(Course, course_id) is None:
            raise CourseNotFoundError(course_id)
        if knowledge_point_id is not None:
            point = session.get(KnowledgePoint, knowledge_point_id)
            if point is None:
                raise KnowledgePointNotFoundError(knowledge_point_id)
            if point.course_id != course_id:
                raise ValidationError("知识点不属于该课程。")
        if problem_id is not None:
            problem = session.get(Problem, problem_id)
            if problem is None:
                raise ProblemNotFoundError(problem_id)
            if problem.course_id != course_id:
                raise ValidationError("题目不属于该课程。")
        if mistake_id is not None:
            mistake = session.get(Mistake, mistake_id)
            if mistake is None:
                raise MistakeNotFoundError(mistake_id)
            mistake_problem = session.get(Problem, mistake.problem_id)
            if mistake_problem is None or mistake_problem.course_id != course_id:
                raise ValidationError("错题不属于该课程。")
            if problem_id is not None and mistake.problem_id != problem_id:
                raise ValidationError("错题与关联题目不一致。")

    def create_learning_episode(
        self, course_id: int, title: str, summary: str, *,
        occurred_at: datetime | None = None, knowledge_point_id: int | None = None,
        problem_id: int | None = None, mistake_id: int | None = None,
        learner_state: str | None = None, effective_explanation: str | None = None,
        unresolved_questions: str | None = None, source: str = "manual",
        external_id: str | None = None,
    ) -> LearningEpisode:
        if occurred_at is not None and not isinstance(occurred_at, datetime):
            raise ValidationError("学习事件时间无效。")
        with self._session_factory() as session:
            self._validate_links(session, course_id, knowledge_point_id, problem_id, mistake_id)
            episode = LearningEpisode(
                course_id=course_id, knowledge_point_id=knowledge_point_id,
                problem_id=problem_id, mistake_id=mistake_id,
                occurred_at=occurred_at or utc_now(),
            )
            _apply_text_fields(episode, dict(title=title, summary=summary,
                learner_state=learner_state, effective_explanation=effective_explanation,
                unresolved_questions=unresolved_questions, source=source,
                external_id=external_id), EPISODE_FIELDS, episode=True)
            session.add(episode)
            try:
                session.commit()
                session.refresh(episode)
            except IntegrityError as error:
                session.rollback()
                raise ValidationError("学习事件 external_id 已存在。") from error
            return episode

    def get_learning_episode(self, episode_id: int) -> LearningEpisode | None:
        with self._session_factory() as session:
            return session.get(LearningEpisode, episode_id)

    def get_learning_episode_by_external_id(self, external_id: str) -> LearningEpisode | None:
        with self._session_factory() as session:
            return session.scalar(select(LearningEpisode).where(LearningEpisode.external_id == external_id))

    def update_learning_episode(self, episode_id: int, *,
        course_id: int | object = _UNSET,
        knowledge_point_id: int | None | object = _UNSET,
        problem_id: int | None | object = _UNSET,
        mistake_id: int | None | object = _UNSET,
        occurred_at: datetime | None = None, **fields: str | None,
    ) -> LearningEpisode:
        with self._session_factory() as session:
            episode = session.get(LearningEpisode, episode_id)
            if episode is None:
                raise ValidationError("学习事件已不存在。")
            target_course = episode.course_id if course_id is _UNSET else course_id
            target_point = episode.knowledge_point_id if knowledge_point_id is _UNSET else knowledge_point_id
            target_problem = episode.problem_id if problem_id is _UNSET else problem_id
            target_mistake = episode.mistake_id if mistake_id is _UNSET else mistake_id
            if type(target_course) is not int:
                raise ValidationError("学习事件必须属于一门课程。")
            self._validate_links(session, target_course, target_point, target_problem, target_mistake)
            episode.course_id = target_course
            episode.knowledge_point_id = target_point
            episode.problem_id = target_problem
            episode.mistake_id = target_mistake
            if occurred_at is not None:
                if not isinstance(occurred_at, datetime):
                    raise ValidationError("学习事件时间无效。")
                episode.occurred_at = occurred_at
            _apply_text_fields(episode, fields, EPISODE_FIELDS, episode=True)
            try:
                session.commit()
                session.refresh(episode)
            except IntegrityError as error:
                session.rollback()
                raise ValidationError("学习事件 external_id 已存在。") from error
            return episode

    def delete_learning_episode(self, episode_id: int) -> bool:
        with self._session_factory() as session:
            episode = session.get(LearningEpisode, episode_id)
            if episode is None:
                return False
            session.delete(episode)
            session.commit()
            return True

    def list_course_episodes(self, course_id: int, limit: int = 100) -> list[LearningEpisode]:
        return self.list_recent_episodes(limit=limit, course_id=course_id)

    def list_knowledge_point_episodes(self, knowledge_point_id: int,
                                      limit: int = 100) -> list[LearningEpisode]:
        return self.list_recent_episodes(limit=limit, knowledge_point_id=knowledge_point_id)

    def list_recent_episodes(self, limit: int = 100, *, course_id: int | None = None,
                             knowledge_point_id: int | None = None,
                             problem_id: int | None = None,
                             mistake_id: int | None = None) -> list[LearningEpisode]:
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValidationError("学习事件列表上限无效。")
        statement = select(LearningEpisode)
        if course_id is not None:
            statement = statement.where(LearningEpisode.course_id == course_id)
        if knowledge_point_id is not None:
            statement = statement.where(LearningEpisode.knowledge_point_id == knowledge_point_id)
        if problem_id is not None:
            statement = statement.where(LearningEpisode.problem_id == problem_id)
        if mistake_id is not None:
            statement = statement.where(LearningEpisode.mistake_id == mistake_id)
        statement = statement.order_by(LearningEpisode.occurred_at.desc(),
                                       LearningEpisode.id.desc()).limit(limit)
        with self._session_factory() as session:
            return list(session.scalars(statement).all())
