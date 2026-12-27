"""复用 StudySession 持久化课堂状态与精简事件，不调用 AI。"""

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from studyos.ai.classroom_types import ClassSessionSummary, MemoryCandidate
from studyos.core.exceptions import ValidationError
from studyos.database.models import (
    Course, KnowledgePoint, Mistake, Problem, StudySession, utc_now,
)
from studyos.database.session import SessionLocal
from studyos.services.memory_service import MemoryService


CLASSROOM_ACTIVITY = "classroom"
CLASSROOM_FORMAT = "studyos_classroom_v1"
ANSWER_EVENT_CHARS = 4000
QUESTION_EVENT_CHARS = 1200


def _aware(value: datetime) -> datetime:
    """SQLite 读出的无时区时间沿用项目的 UTC 时间策略。"""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _decode(record: StudySession) -> dict | None:
    if record.activity != CLASSROOM_ACTIVITY:
        return None
    try:
        payload = json.loads(record.result or "")
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("kind") != CLASSROOM_FORMAT:
        return None
    if not isinstance(payload.get("events"), list):
        return None
    return payload


def _encode(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def candidate_digest(candidate: MemoryCandidate) -> str:
    """用建议原文识别已确认项，避免页面重跑重复应用。"""
    return hashlib.sha256(json.dumps(candidate.model_dump(),
        ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class ClassroomSessionSnapshot:
    id: int
    course_id: int
    course_name: str
    started_at: datetime
    ended_at: datetime | None
    duration_minutes: int
    events: tuple[dict, ...]
    summary: ClassSessionSummary | None
    applied_candidates: tuple[str, ...]

    @property
    def active(self) -> bool:
        return self.ended_at is None


class ClassroomSessionService:
    """把课堂事实保存在现有 StudySession.result 的带版本 JSON 中。"""

    def __init__(self, session_factory: Callable[[], Session] = SessionLocal,
                 clock: Callable[[], datetime] = utc_now) -> None:
        self._session_factory = session_factory
        self._clock = clock

    @staticmethod
    def _snapshot(record: StudySession, payload: dict) -> ClassroomSessionSnapshot:
        ended = payload.get("ended_at")
        summary = payload.get("summary")
        return ClassroomSessionSnapshot(
            id=record.id, course_id=record.course_id, course_name=record.course.name,
            started_at=_aware(record.created_at),
            ended_at=datetime.fromisoformat(ended) if ended else None,
            duration_minutes=record.duration_minutes,
            events=tuple(payload["events"]),
            summary=ClassSessionSummary.model_validate(summary) if summary else None,
            applied_candidates=tuple(payload.get("applied_candidates", [])),
        )

    @staticmethod
    def _active_record(session: Session) -> tuple[StudySession, dict] | None:
        records = session.scalars(select(StudySession).where(
            StudySession.activity == CLASSROOM_ACTIVITY).order_by(StudySession.id.desc())).all()
        for record in records:
            payload = _decode(record)
            if payload is not None and payload.get("ended_at") is None:
                return record, payload
        return None

    def get_active_session(self) -> ClassroomSessionSnapshot | None:
        with self._session_factory() as session:
            found = self._active_record(session)
            return self._snapshot(*found) if found else None

    def get_session(self, session_id: int) -> ClassroomSessionSnapshot | None:
        with self._session_factory() as session:
            record = session.get(StudySession, session_id)
            payload = _decode(record) if record is not None else None
            return self._snapshot(record, payload) if payload else None

    def list_recent_sessions(self, course_id: int, limit: int = 5) -> list[ClassroomSessionSnapshot]:
        with self._session_factory() as session:
            records = session.scalars(select(StudySession).where(
                StudySession.activity == CLASSROOM_ACTIVITY,
                StudySession.course_id == course_id
            ).order_by(StudySession.id.desc()).limit(limit * 3)).all()
            return [self._snapshot(record, payload) for record in records
                    if (payload := _decode(record)) is not None][:limit]

    def start_session(self, course_id: int) -> ClassroomSessionSnapshot:
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if session.get(Course, course_id) is None:
                raise ValidationError("课程不存在。")
            active = self._active_record(session)
            if active:
                raise ValidationError(f"当前有一节课堂正在进行：{active[0].course.name}。请先结束当前课堂。")
            started = _aware(self._clock())
            payload = {"kind": CLASSROOM_FORMAT, "ended_at": None, "events": [],
                       "summary": None, "applied_candidates": []}
            record = StudySession(course_id=course_id, date=started.date(),
                                  duration_minutes=0, activity=CLASSROOM_ACTIVITY,
                                  result=_encode(payload), created_at=started)
            session.add(record)
            session.commit()
            session.refresh(record)
            return self._snapshot(record, payload)

    def end_session(self, session_id: int) -> ClassroomSessionSnapshot:
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            record = session.get(StudySession, session_id)
            payload = _decode(record) if record is not None else None
            if payload is None:
                raise ValidationError("课堂不存在。")
            if payload.get("ended_at") is None:
                ended = _aware(self._clock())
                started = _aware(record.created_at)
                if ended < started:
                    ended = started
                payload["ended_at"] = ended.isoformat()
                record.duration_minutes = math.ceil((ended - started).total_seconds() / 60)
                record.result = _encode(payload)
                session.commit()
            return self._snapshot(record, payload)

    def _record_event(self, course_id: int, event_type: str, **fields: object) -> int | None:
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            found = self._active_record(session)
            if found is None or found[0].course_id != course_id:
                return None
            record, payload = found
            event_id = len(payload["events"]) + 1
            payload["events"].append({"id": event_id, "type": event_type,
                "occurred_at": _aware(self._clock()).isoformat(), **fields})
            record.result = _encode(payload)
            session.commit()
            return event_id

    def record_ai_exchange(self, course_id: int, question: str, answer: str,
                           image_count: int = 0) -> int | None:
        """仅成功问答写入截断文本，绝不保存图片或 Provider 原始响应。"""
        if not question.strip() or not answer.strip():
            raise ValidationError("课堂问答内容不能为空。")
        return self._record_event(course_id, "ai_question",
            question_text=question[:QUESTION_EVENT_CHARS],
            answer_text=answer[:ANSWER_EVENT_CHARS],
            image_count=max(0, min(image_count, 4)),
            truncated=len(question) > QUESTION_EVENT_CHARS or len(answer) > ANSWER_EVENT_CHARS)

    def record_problem_created(self, problem_id: int) -> int | None:
        with self._session_factory() as session:
            problem = session.get(Problem, problem_id)
            if problem is None:
                raise ValidationError("题目不存在。")
            course_id = problem.course_id
        return self._record_event(course_id, "problem_created", problem_id=problem_id)

    def record_mistake_created(self, mistake_id: int) -> int | None:
        with self._session_factory() as session:
            mistake = session.get(Mistake, mistake_id)
            if mistake is None:
                raise ValidationError("错题不存在。")
            course_id = mistake.problem.course_id
        return self._record_event(course_id, "mistake_created", mistake_id=mistake_id)

    def record_knowledge_point_created(self, point_id: int) -> int | None:
        with self._session_factory() as session:
            point = session.get(KnowledgePoint, point_id)
            if point is None:
                raise ValidationError("知识点不存在。")
            course_id = point.course_id
        return self._record_event(course_id, "knowledge_point_created",
                                  knowledge_point_id=point_id)

    def finalize_summary(self, session_id: int,
                         summary: ClassSessionSummary) -> ClassroomSessionSnapshot:
        """每节课只维护一条 LearningEpisode，成功后清理原始回答正文。"""
        snapshot = self.get_session(session_id)
        if snapshot is None or snapshot.active:
            raise ValidationError("请先结束课堂。")
        external_id = f"class-session-summary:{session_id}"
        memory = MemoryService(self._session_factory)
        fields = dict(summary=summary.session_summary[:1200],
                      learner_state="；".join(summary.resolved_points)[:1200] or None,
                      unresolved_questions="；".join(summary.unresolved_points)[:1200] or None)
        existing = memory.get_learning_episode_by_external_id(external_id)
        if existing is None:
            try:
                memory.create_learning_episode(snapshot.course_id,
                    f"{snapshot.started_at.date().isoformat()} · {snapshot.course_name}课堂总结",
                    fields.pop("summary"), occurred_at=snapshot.ended_at,
                    source="class_session_summary", external_id=external_id, **fields)
            except ValidationError:
                existing = memory.get_learning_episode_by_external_id(external_id)
                if existing is None:
                    raise
        if existing is not None:
            memory.update_learning_episode(existing.id, summary=summary.session_summary[:1200],
                learner_state=fields.get("learner_state"),
                unresolved_questions=fields.get("unresolved_questions"))
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            record = session.get(StudySession, session_id)
            payload = _decode(record) if record is not None else None
            if payload is None:
                raise ValidationError("课堂不存在。")
            payload["summary"] = summary.model_dump()
            for item in payload["events"]:
                if item["type"] == "ai_question":
                    item.pop("answer_text", None)
            record.result = _encode(payload)
            session.commit()
            return self._snapshot(record, payload)

    def apply_memory_candidate(self, session_id: int, index: int,
                               final_text: str, field_name: str = "notes") -> bool:
        """仅显式确认后写入现有 MemoryService，并防止同一候选重复应用。"""
        snapshot = self.get_session(session_id)
        if snapshot is None or snapshot.summary is None:
            raise ValidationError("课堂总结尚未生成。")
        if not 0 <= index < len(snapshot.summary.memory_candidates):
            raise ValidationError("学习记忆建议不存在。")
        candidate: MemoryCandidate = snapshot.summary.memory_candidates[index]
        content = final_text.strip()
        if not content or len(content) > 8000:
            raise ValidationError("学习记忆内容须为 1 至 8000 字。")
        digest = candidate_digest(candidate)
        if digest in snapshot.applied_candidates:
            return False
        memory = MemoryService(self._session_factory)
        if candidate.type == "course":
            if candidate.target_id not in (None, snapshot.course_id):
                raise ValidationError("建议目标不属于本节课程。")
            allowed = {"notes", "recurring_confusions", "effective_explanations", "open_questions"}
            if field_name not in allowed:
                raise ValidationError("课程记忆字段无效。")
            memory.upsert_course_memory(snapshot.course_id, **{field_name: content})
        elif candidate.type == "knowledge_point":
            with self._session_factory() as session:
                point = session.get(KnowledgePoint, candidate.target_id)
                if point is None or point.course_id != snapshot.course_id:
                    raise ValidationError("知识点不属于本节课程。")
            allowed = {"notes", "confusions", "effective_explanations", "open_questions"}
            if field_name not in allowed:
                raise ValidationError("知识点记忆字段无效。")
            memory.upsert_knowledge_point_memory(candidate.target_id, **{field_name: content})
        else:
            if candidate.target_id not in (None, snapshot.course_id):
                raise ValidationError("学习事件目标不属于本节课程。")
            external_id = f"class-session-memory:{session_id}:{digest}"
            if memory.get_learning_episode_by_external_id(external_id) is None:
                memory.create_learning_episode(snapshot.course_id, content[:100], content[:1200],
                    occurred_at=snapshot.ended_at, source="class_session_memory",
                    external_id=external_id)
        with self._session_factory() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            record = session.get(StudySession, session_id)
            payload = _decode(record) if record is not None else None
            if payload is None:
                raise ValidationError("课堂不存在。")
            applied = payload.setdefault("applied_candidates", [])
            if digest not in applied:
                applied.append(digest)
                record.result = _encode(payload)
                session.commit()
        return True
