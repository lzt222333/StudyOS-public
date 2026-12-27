"""临时 SQLite 中的课堂状态、事件、总结和记忆确认。"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from studyos.ai.classroom_types import ClassSessionSummary, MemoryCandidate
from studyos.ai.context import ContextBuilder
from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.workflows import summarize_classroom
from studyos.core.exceptions import ValidationError
from studyos.database.models import KnowledgePoint, LearningEpisode, Mistake, StudySession
from studyos.services.classroom_session_service import ClassroomSessionService
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _summary(course_id, point_id):
    return ClassSessionSummary(
        session_summary="本节讨论了独立源置零。", topics=["叠加定理"],
        questions_asked=["为什么开路？"], resolved_points=["理解了独立源置零"],
        unresolved_points=["电压源短路仍需复习"], new_content=["新增一题"],
        mistake_findings=["易混淆源置零"], next_steps=["复习例题"],
        memory_candidates=[
            MemoryCandidate(type="course", target_id=course_id,
                content="曾混淆电流源开路", reason="本节有提问",
                evidence_keys=["EVENT:1:1", "MEMORY:PROFILE", "FAKE:999"]),
            MemoryCandidate(type="knowledge_point", target_id=point_id,
                content="独立源置零仍有疑问", reason="课堂错题", evidence_keys=[]),
            MemoryCandidate(type="episode", content="用户关注叠加定理的物理意义",
                reason="本节问答", evidence_keys=[]),
        ], evidence_keys=["SESSION:1", "MEMORY:PROFILE", "FAKE:999"], limitations=[])


def test_start_restore_single_active_end_idempotent_and_cross_day(session_factory):
    courses = CourseService(session_factory)
    first = courses.create_course("电路基础")
    second = courses.create_course("概率论")
    now = [datetime(2026, 9, 25, 14, 3, tzinfo=timezone.utc)]
    classroom = ClassroomSessionService(session_factory, clock=lambda: now[0])
    started = classroom.start_session(first.id)
    assert started.active and started.course_id == first.id
    assert started.started_at == now[0] and started.duration_minutes == 0
    restored = ClassroomSessionService(session_factory).get_active_session()
    assert restored.id == started.id
    with pytest.raises(ValidationError, match="正在进行"):
        classroom.start_session(second.id)
    now[0] += timedelta(hours=18, minutes=2)
    assert classroom.get_active_session().active
    ended = classroom.end_session(started.id)
    assert not ended.active and ended.duration_minutes == 1082
    assert classroom.end_session(started.id).ended_at == ended.ended_at
    assert classroom.get_active_session() is None
    assert classroom.start_session(second.id).id != started.id
    with session_factory() as session:
        record = session.get(StudySession, started.id)
        assert record.activity == "classroom" and record.date.isoformat() == "2026-09-25"


def test_events_course_isolation_context_budget_and_memory(session_factory):
    courses = CourseService(session_factory)
    points = KnowledgePointService(session_factory)
    problems = ProblemService(session_factory)
    mistakes = MistakeService(session_factory)
    memory = MemoryService(session_factory)
    course = courses.create_course("电路基础", language="ru")
    other = courses.create_course("概率论")
    point = points.create_knowledge_point(course.id, "独立源置零")
    problem = problems.create_problem(course.id, "求等效电路", knowledge_point_id=point.id)
    mistake = mistakes.create_mistake(problem.id, my_answer="错误")
    other_problem = problems.create_problem(other.id, "无关旧题")
    memory.upsert_learner_profile(learning_preferences="先讲物理意义")
    memory.upsert_course_memory(course.id, recurring_confusions="电流源开路")
    memory.upsert_knowledge_point_memory(point.id, confusions="源置零")
    memory.create_learning_episode(course.id, "历史", "以前问过电源置零")
    classroom = ClassroomSessionService(session_factory)
    started = classroom.start_session(course.id)
    assert classroom.record_ai_exchange(course.id, "为什么开路？", "因为电流源置零", 1) == 1
    assert classroom.record_ai_exchange(other.id, "无关", "无关") is None
    assert classroom.record_problem_created(other_problem.id) is None
    assert classroom.record_problem_created(problem.id) == 2
    assert classroom.record_mistake_created(mistake.id) == 3
    assert classroom.record_knowledge_point_created(point.id) == 4
    ended = classroom.end_session(started.id)
    context = ContextBuilder(courses, points, problems, mistakes).build_classroom_context(ended)
    keys = {item.key for item in context.items}
    assert {f"SESSION:{started.id}", f"EVENT:{started.id}:1", f"PROBLEM:{problem.id}",
            f"MISTAKE:{mistake.id}", f"KP:{point.id}", "MEMORY:PROFILE",
            f"MEMORY:COURSE:{course.id}", f"MEMORY:KP:{point.id}"} <= keys
    assert f"PROBLEM:{other_problem.id}" not in keys
    assert len(ended.events) == 4
    assert context.scope == f"study_session:{started.id}"
    assert next(item for item in context.items if item.key == f"EVENT:{started.id}:1").data["image_count"] == 1


def test_summary_failure_retry_unique_episode_and_memory_confirmation(session_factory):
    courses = CourseService(session_factory)
    points = KnowledgePointService(session_factory)
    problems = ProblemService(session_factory)
    mistakes = MistakeService(session_factory)
    memory = MemoryService(session_factory)
    course = courses.create_course("电路基础")
    other = courses.create_course("概率论")
    point = points.create_knowledge_point(course.id, "独立源置零")
    foreign_point = points.create_knowledge_point(other.id, "概率分布")
    existing_problem = problems.create_problem(course.id, "原题", knowledge_point_id=point.id)
    existing_mistake = mistakes.create_mistake(existing_problem.id, my_answer="错")
    memory.upsert_course_memory(course.id, recurring_confusions="已有困惑")
    classroom = ClassroomSessionService(session_factory)
    started = classroom.start_session(course.id)
    classroom.record_ai_exchange(course.id, "为什么开路？", "讲解" * 2500, 1)
    ended = classroom.end_session(started.id)
    fake = FakeAIProvider(structured=_summary(course.id, point.id), error="timeout")
    context = ContextBuilder(courses, points, problems, mistakes).build_classroom_context(ended)
    with pytest.raises(Exception):
        summarize_classroom(fake, context)
    assert not classroom.get_session(started.id).active
    assert memory.get_learning_episode_by_external_id(f"class-session-summary:{started.id}") is None
    fake.error = None
    summary = summarize_classroom(fake, context)
    assert summary.evidence_keys == [f"SESSION:{started.id}"]
    assert summary.memory_candidates[0].evidence_keys == [f"EVENT:{started.id}:1"]
    classroom.finalize_summary(started.id, summary)
    classroom.finalize_summary(started.id, summary)
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(LearningEpisode)
            .where(LearningEpisode.external_id == f"class-session-summary:{started.id}")) == 1
        assert session.get(KnowledgePoint, point.id).mastery == 0
        assert session.get(KnowledgePoint, point.id).last_review is None
        assert session.get(Mistake, existing_mistake.id).review_count == 0
        assert not session.get(Mistake, existing_mistake.id).resolved
    assert "answer_text" not in classroom.get_session(started.id).events[0]
    assert memory.get_course_memory(course.id).recurring_confusions == "已有困惑"
    assert classroom.apply_memory_candidate(started.id, 0,
        "已有困惑\n曾混淆电流源开路", "recurring_confusions")
    assert not classroom.apply_memory_candidate(started.id, 0,
        "重复", "recurring_confusions")
    assert memory.get_course_memory(course.id).recurring_confusions == "已有困惑\n曾混淆电流源开路"
    assert classroom.apply_memory_candidate(started.id, 1, "独立源置零仍有疑问", "confusions")
    assert memory.get_knowledge_point_memory(point.id).confusions == "独立源置零仍有疑问"
    assert classroom.apply_memory_candidate(started.id, 2, "用户关注物理意义")
    assert memory.get_learning_episode_by_external_id(
        f"class-session-memory:{started.id}:" + classroom.get_session(started.id).applied_candidates[-1])
    changed = _summary(course.id, foreign_point.id)
    classroom.finalize_summary(started.id, changed)
    with pytest.raises(ValidationError, match="不属于"):
        classroom.apply_memory_candidate(started.id, 1, "不应写入", "notes")
    assert memory.get_knowledge_point_memory(foreign_point.id) is None
    with session_factory() as session:
        assert session.get(KnowledgePoint, point.id).mastery == 0
        assert session.get(KnowledgePoint, point.id).last_review is None
        assert session.get(Mistake, existing_mistake.id).review_count == 0
        assert not session.get(Mistake, existing_mistake.id).resolved


def test_same_course_sessions_are_separate_and_long_context_is_marked(session_factory):
    courses = CourseService(session_factory)
    points = KnowledgePointService(session_factory)
    problems = ProblemService(session_factory)
    mistakes = MistakeService(session_factory)
    course = courses.create_course("电路基础")
    classroom = ClassroomSessionService(session_factory)
    first = classroom.start_session(course.id)
    classroom.record_ai_exchange(course.id, "上午的问题", "上午的回答")
    classroom.end_session(first.id)
    classroom.finalize_summary(first.id, ClassSessionSummary(session_summary="上午的课"))

    second = classroom.start_session(course.id)
    for index in range(80):
        classroom.record_ai_exchange(course.id, f"下午问题 {index} " + "问" * 350,
                                     "答" * 500)
    classroom.end_session(second.id)
    context = ContextBuilder(courses, points, problems, mistakes).build_classroom_context(
        classroom.get_session(second.id))
    keys = {item.key for item in context.items}
    assert f"SESSION:{second.id}" in keys
    assert f"EVENT:{first.id}:1" not in keys
    assert f"EVENT:{second.id}:80" in keys
    assert context.truncated
    summary = summarize_classroom(FakeAIProvider(structured=ClassSessionSummary(
        session_summary="下午的课")), context)
    assert any("截断" in item for item in summary.limitations)
    classroom.finalize_summary(second.id, summary)
    memory = MemoryService(session_factory)
    assert memory.get_learning_episode_by_external_id(f"class-session-summary:{first.id}")
    assert memory.get_learning_episode_by_external_id(f"class-session-summary:{second.id}")
