"""MemoryService 的归属验证、写入和保护字段测试。"""

from datetime import datetime, timedelta, timezone

import pytest

from studyos.core.exceptions import (
    CourseNotFoundError, KnowledgePointNotFoundError, MistakeNotFoundError,
    ProblemNotFoundError, ValidationError,
)
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _services(factory):
    return (CourseService(factory), KnowledgePointService(factory),
            ProblemService(factory), MistakeService(factory), MemoryService(factory))


def test_profile_and_course_point_upsert_do_not_change_fact_fields(session_factory):
    courses, points, problems, mistakes, memory = _services(session_factory)
    course = courses.create_course("电路基础")
    point = points.create_knowledge_point(course.id, "叠加定理")
    problem = problems.create_problem(course.id, "题目", knowledge_point_id=point.id)
    mistake = mistakes.create_mistake(problem.id)
    assert memory.get_learner_profile() is None
    profile = memory.upsert_learner_profile(summary=" 学习画像 ")
    assert profile.id == 1 and profile.summary == "学习画像"
    assert memory.upsert_learner_profile(notes="备注").summary == "学习画像"
    assert memory.upsert_course_memory(course.id, summary="课程总结").summary == "课程总结"
    assert memory.upsert_course_memory(course.id, notes="备注").summary == "课程总结"
    assert memory.upsert_knowledge_point_memory(point.id, understood="已有理解").understood == "已有理解"
    assert points.get_knowledge_point(point.id).mastery == 0
    assert points.get_knowledge_point(point.id).last_review is None
    assert mistakes.get_mistake(mistake.id).review_count == 0
    assert mistakes.get_mistake(mistake.id).resolved is False
    with pytest.raises(CourseNotFoundError):
        memory.upsert_course_memory(9999, summary="无效")
    with pytest.raises(KnowledgePointNotFoundError):
        memory.upsert_knowledge_point_memory(9999, understood="无效")


def test_episode_relations_listing_edit_delete_and_external_id(session_factory):
    courses, points, problems, mistakes, memory = _services(session_factory)
    first = courses.create_course("电路基础")
    second = courses.create_course("概率论")
    point = points.create_knowledge_point(first.id, "叠加定理")
    other_point = points.create_knowledge_point(second.id, "概率")
    problem = problems.create_problem(first.id, "题目")
    other_problem = problems.create_problem(second.id, "别的题目")
    mistake = mistakes.create_mistake(problem.id)
    other_mistake = mistakes.create_mistake(other_problem.id)
    now = datetime.now(timezone.utc)
    episode = memory.create_learning_episode(first.id, "澄清", "简短摘要",
        occurred_at=now - timedelta(days=1), knowledge_point_id=point.id,
        problem_id=problem.id, mistake_id=mistake.id, external_id="episode-001")
    later = memory.create_learning_episode(first.id, "后续", "还有问题", occurred_at=now)
    assert [item.id for item in memory.list_course_episodes(first.id)] == [later.id, episode.id]
    assert [item.id for item in memory.list_knowledge_point_episodes(point.id)] == [episode.id]
    assert memory.get_learning_episode_by_external_id("episode-001").id == episode.id
    with pytest.raises(ValidationError):
        memory.create_learning_episode(first.id, "重复", "摘要", external_id="episode-001")
    updated = memory.update_learning_episode(episode.id, summary="更新摘要", knowledge_point_id=None)
    assert updated.summary == "更新摘要" and updated.knowledge_point_id is None
    assert memory.delete_learning_episode(episode.id)
    assert memory.get_learning_episode(episode.id) is None
    assert not memory.delete_learning_episode(episode.id)
    for kwargs, expected in (
        ({"course_id": 9999}, CourseNotFoundError),
        ({"knowledge_point_id": 9999}, KnowledgePointNotFoundError),
        ({"problem_id": 9999}, ProblemNotFoundError),
        ({"mistake_id": 9999}, MistakeNotFoundError),
        ({"knowledge_point_id": other_point.id}, ValidationError),
        ({"problem_id": other_problem.id}, ValidationError),
        ({"mistake_id": other_mistake.id}, ValidationError),
    ):
        with pytest.raises(expected):
            memory.create_learning_episode(kwargs.get("course_id", first.id), "无效", "摘要",
                **{key: value for key, value in kwargs.items() if key != "course_id"})
