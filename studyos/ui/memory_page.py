"""低频维护的学习记忆页面；只有保存或确认导入才写入。"""

import hashlib
import logging
from datetime import datetime, timezone

import streamlit as st

from studyos.core.exceptions import StudyOSError, ValidationError
from studyos.importers.memory_seed import SeedPreview, apply_seed, build_preview, parse_seed
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import (
    COURSE_FIELDS, POINT_FIELDS, PROFILE_FIELDS, MemoryService,
)
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.ui.messages import friendly_error


LOGGER = logging.getLogger(__name__)
FIELD_LABELS = {
    "summary": "概述", "learning_preferences": "学习偏好",
    "language_preferences": "语言偏好", "teaching_context": "教学背景",
    "stable_understandings": "稳定理解", "recurring_confusions": "反复困惑",
    "effective_explanations": "有效解释", "open_questions": "待解决问题",
    "understood": "已理解", "confusions": "曾经困惑", "notes": "备注",
}


def _error(error: Exception) -> None:
    if isinstance(error, ValidationError):
        st.error(str(error))
    elif isinstance(error, StudyOSError):
        st.error(friendly_error(error))
    else:
        LOGGER.exception("学习记忆操作失败", exc_info=error)
        st.error("学习记忆操作失败，请查看启动终端日志。")


def _text_inputs(prefix: str, fields: tuple[str, ...], record) -> dict[str, str | None]:
    values = {}
    for name in fields:
        value = st.text_area(FIELD_LABELS[name], value=getattr(record, name) or "" if record else "",
                             key=f"{prefix}_{name}", height=100)
        values[name] = value or None
    return values


def _profile_tab(memory: MemoryService) -> None:
    profile = memory.get_learner_profile()
    with st.form("memory_profile_form"):
        fields = _text_inputs("memory_profile", PROFILE_FIELDS, profile)
        submitted = st.form_submit_button("保存学习画像", type="primary")
    if submitted:
        try:
            memory.upsert_learner_profile(**fields)
        except Exception as error:
            _error(error)
        else:
            st.success("学习画像已保存。")


def _course_tab(courses: CourseService, memory: MemoryService) -> None:
    all_courses = courses.list_courses()
    if not all_courses:
        st.info("暂无课程。")
        return
    by_id = {course.id: course for course in all_courses}
    course_id = st.selectbox("选择课程", list(by_id),
                             format_func=lambda value: by_id[value].name,
                             key="memory_course_select")
    record = memory.get_course_memory(course_id)
    with st.form(f"memory_course_form_{course_id}"):
        fields = _text_inputs(f"memory_course_{course_id}", COURSE_FIELDS, record)
        submitted = st.form_submit_button("保存课程记忆", type="primary")
    if submitted:
        try:
            memory.upsert_course_memory(course_id, **fields)
        except Exception as error:
            _error(error)
        else:
            st.success("课程记忆已保存。")


def _point_tab(courses: CourseService, points: KnowledgePointService,
               memory: MemoryService) -> None:
    all_courses = courses.list_courses()
    if not all_courses:
        st.info("暂无课程。")
        return
    by_id = {course.id: course for course in all_courses}
    course_id = st.selectbox("选择课程", list(by_id),
                             format_func=lambda value: by_id[value].name,
                             key="memory_point_course")
    course_points = points.list_knowledge_points(course_id=course_id)
    if not course_points:
        st.info("这门课程暂无知识点。")
        return
    point_by_id = {point.id: point for point in course_points}
    point_id = st.selectbox("选择知识点", list(point_by_id),
                            format_func=lambda value: point_by_id[value].name,
                            key=f"memory_point_select_{course_id}")
    record = memory.get_knowledge_point_memory(point_id)
    with st.form(f"memory_point_form_{point_id}"):
        fields = _text_inputs(f"memory_point_{point_id}", POINT_FIELDS, record)
        submitted = st.form_submit_button("保存知识点记忆", type="primary")
    if submitted:
        try:
            memory.upsert_knowledge_point_memory(point_id, **fields)
        except Exception as error:
            _error(error)
        else:
            st.success("知识点记忆已保存。")


def _episode_form(prefix: str, course_id: int, points: KnowledgePointService,
                  problems: ProblemService, mistakes: MistakeService, episode=None) -> tuple[dict, bool]:
    point_options = [None, *[p.id for p in points.list_knowledge_points(course_id=course_id)]]
    problem_options = [None, *[p.id for p in problems.list_problems(course_id=course_id)]]
    mistake_options = [None, *[m.id for m in mistakes.list_mistakes(course_id=course_id)]]
    point_names = {p.id: p.name for p in points.list_knowledge_points(course_id=course_id)}
    problem_names = {p.id: p.question[:60] for p in problems.list_problems(course_id=course_id)}
    mistake_names = {m.id: m.problem.question[:60] for m in mistakes.list_mistakes(course_id=course_id)}
    point_id = st.selectbox("关联知识点（可选）", point_options,
                            index=point_options.index(episode.knowledge_point_id) if episode and episode.knowledge_point_id in point_options else 0,
                            format_func=lambda value: "不关联" if value is None else point_names[value],
                            key=f"{prefix}_point")
    problem_id = st.selectbox("关联题目（可选）", problem_options,
                              index=problem_options.index(episode.problem_id) if episode and episode.problem_id in problem_options else 0,
                              format_func=lambda value: "不关联" if value is None else problem_names[value],
                              key=f"{prefix}_problem")
    mistake_id = st.selectbox("关联错题（可选）", mistake_options,
                              index=mistake_options.index(episode.mistake_id) if episode and episode.mistake_id in mistake_options else 0,
                              format_func=lambda value: "不关联" if value is None else mistake_names[value],
                              key=f"{prefix}_mistake")
    occurred_at = st.text_input("发生时间（ISO 格式）",
        value=episode.occurred_at.isoformat() if episode else datetime.now(timezone.utc).isoformat(timespec="minutes"),
        key=f"{prefix}_occurred_at")
    title = st.text_input("标题", value=episode.title if episode else "", key=f"{prefix}_title")
    summary = st.text_area("事件摘要", value=episode.summary if episode else "", key=f"{prefix}_summary")
    learner_state = st.text_area("当时的理解或困难", value=episode.learner_state or "" if episode else "", key=f"{prefix}_state")
    effective_explanation = st.text_area("有效解释", value=episode.effective_explanation or "" if episode else "", key=f"{prefix}_explanation")
    unresolved_questions = st.text_area("尚未解决的问题", value=episode.unresolved_questions or "" if episode else "", key=f"{prefix}_questions")
    source = st.text_input("来源", value=episode.source if episode else "manual", key=f"{prefix}_source")
    submitted = st.form_submit_button("保存学习事件", type="primary")
    return dict(knowledge_point_id=point_id, problem_id=problem_id, mistake_id=mistake_id,
                occurred_at=occurred_at, title=title, summary=summary,
                learner_state=learner_state or None,
                effective_explanation=effective_explanation or None,
                unresolved_questions=unresolved_questions or None, source=source), submitted


def _occurred_at(value: str) -> datetime:
    """将表单 ISO 时间转换为事件时间。"""
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise ValidationError("发生时间请使用 ISO 格式，例如 2026-09-25T14:30:00+08:00。") from error


def _episode_tab(courses: CourseService, points: KnowledgePointService,
                 problems: ProblemService, mistakes: MistakeService,
                 memory: MemoryService) -> None:
    all_courses = courses.list_courses()
    if not all_courses:
        st.info("暂无课程。")
        return
    by_id = {course.id: course for course in all_courses}
    course_id = st.selectbox("选择课程", list(by_id),
                             format_func=lambda value: by_id[value].name,
                             key="memory_episode_course")
    episodes = memory.list_course_episodes(course_id)
    st.caption(f"当前课程有 {len(episodes)} 条近期学习事件。")
    with st.expander("新增学习事件"):
        with st.form(f"memory_episode_create_{course_id}"):
            values, submitted = _episode_form(f"memory_create_{course_id}", course_id,
                                               points, problems, mistakes)
        if submitted:
            try:
                values["occurred_at"] = _occurred_at(values["occurred_at"])
                memory.create_learning_episode(course_id, **values)
            except Exception as error:
                _error(error)
            else:
                st.session_state["studyos_success"] = "学习事件已新增。"
                st.rerun()
    if not episodes:
        return
    by_episode_id = {episode.id: episode for episode in episodes}
    episode_id = st.selectbox("查看或编辑事件", list(by_episode_id),
        format_func=lambda value: f"{by_episode_id[value].title} · {by_episode_id[value].occurred_at:%Y-%m-%d}",
        key=f"memory_episode_select_{course_id}")
    selected = by_episode_id[episode_id]
    with st.form(f"memory_episode_edit_{episode_id}"):
        values, submitted = _episode_form(f"memory_edit_{episode_id}", course_id,
                                           points, problems, mistakes, selected)
    if submitted:
        try:
            values["occurred_at"] = _occurred_at(values["occurred_at"])
            memory.update_learning_episode(episode_id, **values)
        except Exception as error:
            _error(error)
        else:
            st.session_state["studyos_success"] = "学习事件已更新。"
            st.rerun()
    with st.expander("删除这条学习事件"):
        confirmed = st.checkbox(f"确认删除：{selected.title}", key=f"memory_episode_delete_confirm_{episode_id}")
        clicked = st.button("删除学习事件", key=f"memory_episode_delete_{episode_id}", disabled=not confirmed)
        if clicked and confirmed:
            try:
                memory.delete_learning_episode(episode_id)
            except Exception as error:
                _error(error)
            else:
                st.session_state["studyos_success"] = "学习事件已删除。"
                st.rerun()


def _seed_tab(courses: CourseService, points: KnowledgePointService,
              memory: MemoryService) -> None:
    st.caption("上传 JSON 后先解析与预览；只有确认导入才写入学习记忆。未匹配课程或知识点不会自动创建。")
    uploaded = st.file_uploader("选择 Memory Seed JSON", type=["json"], key="memory_seed_file")
    if uploaded is None:
        st.session_state.pop("memory_seed_preview", None)
        return
    data = uploaded.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    if st.session_state.get("memory_seed_digest") != digest:
        st.session_state.pop("memory_seed_preview", None)
    if st.button("解析并预览 Seed", key="memory_seed_preview_button"):
        try:
            preview = build_preview(parse_seed(data), courses, points, memory)
        except Exception as error:
            _error(error)
        else:
            st.session_state["memory_seed_preview"] = preview
            st.session_state["memory_seed_digest"] = digest
    preview = st.session_state.get("memory_seed_preview")
    if preview is None:
        return
    render_seed_preview(preview, courses, points, memory)


def render_seed_preview(preview: SeedPreview, courses: CourseService,
                        points: KnowledgePointService, memory: MemoryService) -> None:
    """预览与冲突选择独立渲染，便于临时数据库界面验收。"""
    st.subheader("导入预览")
    for kind, label in (("profile", "学习画像"), ("course", "课程记忆"),
                        ("point", "知识点记忆"), ("episode", "学习事件")):
        st.caption(f"{label}：{preview.count(kind)} 条")
    course_rows = [row for row in preview.rows if row.kind == "course"]
    st.markdown("**Course Memory 匹配**")
    st.caption("已匹配：" + ("、".join(row.label for row in course_rows
                               if row.action != "unresolved") or "无"))
    st.caption("未匹配：" + ("、".join(row.label for row in course_rows
                               if row.action == "unresolved") or "无"))
    point_rows = [row for row in preview.rows if row.kind == "point"]
    st.markdown("**KnowledgePoint Memory 匹配**")
    for row in point_rows:
        course_name = preview.seed.knowledge_point_memories[int(row.key.split(":")[1])].course_name
        status = "未匹配" if row.action == "unresolved" else "已匹配"
        st.caption(f"{course_name} / {row.label}：{status}" + (f"（{row.note}）" if row.note else ""))
    if not point_rows:
        st.caption("无知识点记忆。")
    episode_rows = [row for row in preview.rows if row.kind == "episode"]
    full = sum(row.action == "create" and row.target_id is not None for row in episode_rows)
    course_only = sum(row.action == "create" and row.target_id is None for row in episode_rows)
    unmatched = sum(row.action == "unresolved" for row in episode_rows)
    skipped = sum(row.action == "skip" for row in episode_rows)
    st.markdown("**LearningEpisode 匹配**")
    st.caption(f"完整匹配 {full} 条；仅课程匹配 {course_only} 条；未匹配 {unmatched} 条；重复跳过 {skipped} 条。")
    conflict_rows = [row for row in preview.rows if row.conflicts]
    conflict_fields = sum(len(row.conflicts) for row in conflict_rows)
    if conflict_rows:
        st.caption(f"冲突：有，涉及 {len(conflict_rows)} 条记忆、{conflict_fields} 个字段。")
    else:
        st.caption("冲突：没有。")
    overrides: dict[str, dict[str, str | None]] = {}
    with st.form("memory_seed_confirm_form"):
        for row in preview.rows:
            status = {"create": "新建", "update": "更新空字段", "skip": "跳过",
                      "unresolved": "未匹配"}[row.action]
            st.markdown(f"**{row.label} → {status}**" + (f"（{row.note}）" if row.note else ""))
            for field, (current, incoming) in row.conflicts.items():
                st.caption(f"{FIELD_LABELS[field]}存在冲突；默认保持现有内容。")
                choice = st.selectbox(f"{row.label} · {FIELD_LABELS[field]}",
                    ["保持现有", "使用导入", "手工编辑"], key=f"seed_{row.key}_{field}")
                if choice == "使用导入":
                    overrides.setdefault(row.key, {})[field] = incoming
                elif choice == "手工编辑":
                    overrides.setdefault(row.key, {})[field] = st.text_area(
                        f"手工内容：{row.label} · {FIELD_LABELS[field]}",
                        value=current, key=f"seed_manual_{row.key}_{field}")
                with st.expander("比较现有与导入文本"):
                    st.text("现有：" + current)
                    st.text("导入：" + incoming)
        confirmed = st.form_submit_button("确认导入 Seed", type="primary")
    if confirmed:
        try:
            result = apply_seed(preview.seed, courses, points, memory, overrides)
        except Exception as error:
            _error(error)
        else:
            st.success("导入完成：" + "；".join(f"{name} {count}" for name, count in result.items()))
            st.session_state.pop("memory_seed_preview", None)


def render_memory_page(courses: CourseService, points: KnowledgePointService,
                       problems: ProblemService, mistakes: MistakeService,
                       memory: MemoryService) -> None:
    """将四类长期记忆和 Seed 预览放在一个低频页面。"""
    st.header("学习记忆")
    st.caption("记忆记录长期学习过程，不会直接改变掌握度或复习状态。")
    profile_tab, course_tab, point_tab, episode_tab, seed_tab = st.tabs(
        ["学习画像", "课程记忆", "知识点记忆", "学习事件", "导入 Seed"])
    with profile_tab:
        _profile_tab(memory)
    with course_tab:
        _course_tab(courses, memory)
    with point_tab:
        _point_tab(courses, points, memory)
    with episode_tab:
        _episode_tab(courses, points, problems, mistakes, memory)
    with seed_tab:
        _seed_tab(courses, points, memory)
