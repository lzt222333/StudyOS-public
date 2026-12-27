"""长期记忆与现有 AI Context 合并及预算测试。"""

from datetime import datetime, timedelta, timezone

from studyos.ai.context import ContextBuilder
from studyos.ai.prompts import BASE_INSTRUCTIONS, context_text
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _builder(factory):
    courses = CourseService(factory)
    points = KnowledgePointService(factory)
    problems = ProblemService(factory)
    mistakes = MistakeService(factory)
    memory = MemoryService(factory)
    return ContextBuilder(courses, points, problems, mistakes, memory), (courses, points, problems, mistakes, memory)


def test_all_scopes_include_relevant_memory_before_facts(session_factory):
    builder, (courses, points, problems, mistakes, memory) = _builder(session_factory)
    course = courses.create_course("电路基础")
    point = points.create_knowledge_point(course.id, "叠加定理")
    problem = problems.create_problem(course.id, "题目", knowledge_point_id=point.id)
    mistake = mistakes.create_mistake(problem.id, my_answer="错误")
    memory.upsert_learner_profile(summary="长期画像")
    memory.upsert_course_memory(course.id, recurring_confusions="经常混淆电流源")
    memory.upsert_knowledge_point_memory(point.id, understood="已理解独立源置零")
    episode = memory.create_learning_episode(course.id, "曾经卡住", "讨论过独立源",
                                             knowledge_point_id=point.id)
    global_pack = builder.build_global_context()
    course_pack = builder.build_course_context(course.id)
    problem_pack = builder.build_problem_context(problem.id)
    mistake_pack = builder.build_mistake_context(mistake.id)
    assert [item.key for item in global_pack.items if item.kind == "memory"] == ["MEMORY:PROFILE"]
    assert f"MEMORY:COURSE:{course.id}" in [item.key for item in course_pack.items]
    for pack in (problem_pack, mistake_pack):
        keys = [item.key for item in pack.items]
        assert keys[:4] == ["MEMORY:PROFILE", f"MEMORY:COURSE:{course.id}",
                            f"MEMORY:KP:{point.id}", f"EPISODE:{episode.id}"]
        assert pack.evidence([f"EPISODE:{episode.id}"])[0].kind == "memory"
    payload = context_text(problem_pack)
    assert '"learner_memory"' in payload and '"studyos_facts"' in payload
    assert "Learner Memory 不能直接证明当前 mastery" in BASE_INSTRUCTIONS


def test_episode_limit_truncated_and_empty_memory_compatibility(session_factory):
    builder, (courses, points, problems, mistakes, memory) = _builder(session_factory)
    course = courses.create_course("电路基础")
    point = points.create_knowledge_point(course.id, "叠加定理")
    problem = problems.create_problem(course.id, "题目", knowledge_point_id=point.id)
    assert all(item.kind == "fact" for item in builder.build_problem_context(problem.id).items)
    now = datetime.now(timezone.utc)
    for index in range(12):
        memory.create_learning_episode(course.id, f"事件{index}", "简短摘要",
            occurred_at=now + timedelta(minutes=index), knowledge_point_id=point.id)
    course_pack = builder.build_course_context(course.id)
    problem_pack = builder.build_problem_context(problem.id)
    assert course_pack.truncated and problem_pack.truncated
    assert sum(item.key.startswith("EPISODE:") for item in course_pack.items) <= 10
    assert sum(item.key.startswith("EPISODE:") for item in problem_pack.items) <= 5


def test_long_memory_text_is_locally_truncated(session_factory):
    builder, (courses, points, problems, mistakes, memory) = _builder(session_factory)
    course = courses.create_course("电路基础")
    memory.upsert_learner_profile(summary="长" * 3000)
    pack = builder.build_global_context()
    assert pack.truncated
    assert len(pack.items[0].data["summary"]) <= 800
