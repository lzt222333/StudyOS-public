"""Memory Seed 预览、匹配、冲突与确认导入测试。"""

import json
from datetime import datetime, timezone

import pytest

from studyos.core.exceptions import ValidationError
from studyos.importers.memory_seed import apply_seed, build_preview, parse_seed
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService


def _services(factory):
    return CourseService(factory), KnowledgePointService(factory), MemoryService(factory)


def _seed(**changes):
    data = {
        "schema_version": 1,
        "learner_profile": {"summary": "导入画像"},
        "course_memories": [{"course_name": " 电路基础 ", "summary": "导入课程总结"}],
        "knowledge_point_memories": [
            {"course_name": "电路基础", "knowledge_point_name": "叠加定理", "understood": "理解叠加"},
            {"course_name": "电路基础", "knowledge_point_name": "不存在的概念", "confusions": "困惑"},
        ],
        "learning_episodes": [
            {"external_id": "seed-episode-001", "course_name": "电路基础",
             "knowledge_point_name": "叠加定理", "occurred_at": "2026-09-01T12:00:00+08:00",
             "title": "澄清独立源", "summary": "理解了电流源置零"},
            {"external_id": "seed-episode-002", "course_name": "电路基础",
             "knowledge_point_name": "未建知识点", "occurred_at": "2026-09-02T12:00:00+08:00",
             "title": "仅课程关联", "summary": "留下一个问题"},
        ],
    }
    data.update(changes)
    return parse_seed(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def test_seed_version_and_size_validation():
    with pytest.raises(ValidationError):
        parse_seed('{"schema_version": 2}')
    with pytest.raises(ValidationError):
        parse_seed("{" * 2_000_001)
    with pytest.raises(ValidationError):
        parse_seed("not json")


def test_preview_never_writes_and_confirm_is_idempotent(session_factory):
    courses, points, memory = _services(session_factory)
    course = courses.create_course("电路基础")
    point = points.create_knowledge_point(course.id, "叠加定理")
    seed = _seed()
    preview = build_preview(seed, courses, points, memory)
    assert preview.count("profile") == 1
    assert preview.count("point", "unresolved") == 1
    assert preview.count("episode", "create") == 2
    assert preview.rows[-1].note == "仅关联课程；知识点未匹配"
    assert memory.get_learner_profile() is None
    assert memory.get_course_memory(course.id) is None
    assert memory.list_recent_episodes() == []
    # 用户取消预览时不调用 apply_seed，因此正式记录仍为零。
    assert memory.get_knowledge_point_memory(point.id) is None
    result = apply_seed(seed, courses, points, memory)
    assert result == {"created": 5, "updated": 0, "skipped": 0, "unresolved": 1}
    episodes = memory.list_course_episodes(course.id)
    assert len(episodes) == 2
    assert sum(episode.knowledge_point_id is None for episode in episodes) == 1
    again = apply_seed(seed, courses, points, memory)
    assert again["created"] == 0 and again["updated"] == 0
    assert again["skipped"] == 5 and again["unresolved"] == 1


def test_conflict_defaults_to_keep_and_explicit_override(session_factory):
    courses, points, memory = _services(session_factory)
    course = courses.create_course("电路基础")
    memory.upsert_course_memory(course.id, summary="已有总结")
    seed = _seed(learner_profile=None, knowledge_point_memories=[], learning_episodes=[])
    preview = build_preview(seed, courses, points, memory)
    row = next(row for row in preview.rows if row.kind == "course")
    assert row.conflicts["summary"] == ("已有总结", "导入课程总结")
    assert row.action == "skip"
    apply_seed(seed, courses, points, memory)
    assert memory.get_course_memory(course.id).summary == "已有总结"
    apply_seed(seed, courses, points, memory,
               overrides={row.key: {"summary": "手工整合后的总结"}})
    assert memory.get_course_memory(course.id).summary == "手工整合后的总结"


def test_exact_match_missing_and_ambiguous_course(session_factory):
    courses, points, memory = _services(session_factory)
    courses.create_course("电路基础")
    seed = _seed(learner_profile=None, course_memories=[
        {"course_name": "不存在课程", "summary": "不能猜"}],
        knowledge_point_memories=[], learning_episodes=[])
    preview = build_preview(seed, courses, points, memory)
    assert preview.rows[0].action == "unresolved"
    courses.create_course("电路基础")
    ambiguous = _seed(learner_profile=None, knowledge_point_memories=[], learning_episodes=[])
    assert build_preview(ambiguous, courses, points, memory).rows[0].note == "课程名称有多个精确匹配"
