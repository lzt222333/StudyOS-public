"""临时数据库上的学习记忆页面与 Seed 确认交互。"""

import json

from streamlit.testing.v1 import AppTest

from studyos.importers.memory_seed import build_preview, parse_seed
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _services(factory):
    return (CourseService(factory), KnowledgePointService(factory),
            ProblemService(factory), MistakeService(factory), MemoryService(factory))


def _page(*services):
    from studyos.ui.memory_page import render_memory_page
    render_memory_page(*services)


def _seed_preview(preview, courses, points, memory):
    from studyos.ui.memory_page import render_seed_preview
    render_seed_preview(preview, courses, points, memory)


def _button(app, label):
    return next(button for button in app.button if button.label == label)


def test_memory_page_profile_course_point_and_episode(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    point = services[1].create_knowledge_point(course.id, "叠加定理")
    app = AppTest.from_function(_page, args=services).run()
    assert not app.exception
    app.text_area(key="memory_profile_summary").set_value("更适合先理解直觉")
    app = _button(app, "保存学习画像").click().run()
    assert services[4].get_learner_profile().summary == "更适合先理解直觉"
    app.text_area(key=f"memory_course_{course.id}_summary").set_value("课程进展")
    app = _button(app, "保存课程记忆").click().run()
    assert services[4].get_course_memory(course.id).summary == "课程进展"
    app.text_area(key=f"memory_point_{point.id}_understood").set_value("理解源置零")
    app = _button(app, "保存知识点记忆").click().run()
    assert services[4].get_knowledge_point_memory(point.id).understood == "理解源置零"
    app.text_input(key=f"memory_create_{course.id}_title").set_value("学会叠加")
    app.text_area(key=f"memory_create_{course.id}_summary").set_value("澄清了电流源置零")
    app = _button(app, "保存学习事件").click().run()
    assert not app.exception
    episode = services[4].list_course_episodes(course.id)[0]
    assert episode.title == "学会叠加"
    delete = app.button(key=f"memory_episode_delete_{episode.id}")
    assert delete.disabled
    app.checkbox(key=f"memory_episode_delete_confirm_{episode.id}").set_value(True)
    app = app.run()
    app = app.button(key=f"memory_episode_delete_{episode.id}").click().run()
    assert services[4].get_learning_episode(episode.id) is None


def test_seed_preview_requires_confirm(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    seed = parse_seed(json.dumps({
        "schema_version": 1,
        "course_memories": [{"course_name": "电路基础", "summary": "导入总结"}],
    }, ensure_ascii=False))
    preview = build_preview(seed, services[0], services[1], services[4])
    app = AppTest.from_function(_seed_preview,
        args=(preview, services[0], services[1], services[4])).run()
    assert not app.exception
    assert services[4].get_course_memory(course.id) is None
    app = _button(app, "确认导入 Seed").click().run()
    assert not app.exception
    assert services[4].get_course_memory(course.id).summary == "导入总结"


def test_seed_preview_displays_match_counts_and_conflicts(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    services[1].create_knowledge_point(course.id, "叠加定理")
    services[4].upsert_course_memory(course.id, summary="已有总结")
    services[4].create_learning_episode(course.id, "已有事件", "摘要", external_id="same-id")
    seed = parse_seed(json.dumps({
        "schema_version": 1,
        "course_memories": [
            {"course_name": "电路基础", "summary": "导入总结"},
            {"course_name": "不存在的课程", "summary": "未匹配"},
        ],
        "knowledge_point_memories": [
            {"course_name": "电路基础", "knowledge_point_name": "叠加定理"},
            {"course_name": "电路基础", "knowledge_point_name": "不存在的知识点"},
        ],
        "learning_episodes": [
            {"external_id": "full-id", "course_name": "电路基础",
             "knowledge_point_name": "叠加定理", "occurred_at": "2026-09-13T00:00:00+08:00",
             "title": "完整关联", "summary": "摘要"},
            {"external_id": "course-id", "course_name": "电路基础",
             "occurred_at": "2026-09-13T00:00:00+08:00",
             "title": "仅课程关联", "summary": "摘要"},
            {"external_id": "unmatched-id", "course_name": "不存在的课程",
             "occurred_at": "2026-09-13T00:00:00+08:00",
             "title": "未匹配事件", "summary": "摘要"},
            {"external_id": "same-id", "course_name": "电路基础",
             "occurred_at": "2026-09-13T00:00:00+08:00",
             "title": "重复事件", "summary": "摘要"},
        ],
    }, ensure_ascii=False))
    preview = build_preview(seed, services[0], services[1], services[4])
    app = AppTest.from_function(_seed_preview,
        args=(preview, services[0], services[1], services[4])).run()
    assert not app.exception
    captions = [item.value for item in app.caption]
    assert "已匹配：电路基础" in captions
    assert "未匹配：不存在的课程" in captions
    assert "电路基础 / 叠加定理：已匹配" in captions
    assert "电路基础 / 不存在的知识点：未匹配（未匹配知识点）" in captions
    assert "完整匹配 1 条；仅课程匹配 1 条；未匹配 1 条；重复跳过 1 条。" in captions
    assert "冲突：有，涉及 1 条记忆、1 个字段。" in captions
