"""课程工作区的轻量课堂控制、总结与记忆确认。"""

import hashlib
import logging
from datetime import datetime, timezone

import streamlit as st

from studyos.ai.context import ContextBuilder
from studyos.ai.provider import AIError, friendly_ai_error
from studyos.ai.workflows import summarize_classroom
from studyos.core.exceptions import StudyOSError
from studyos.services.classroom_session_service import (
    ClassroomSessionService, candidate_digest,
)
from studyos.services.memory_service import MemoryService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.ui.ai_page import _provider, open_course_ai
from studyos.ui.messages import friendly_error
from studyos.ui.navigation import open_course


COURSE_FIELDS = {
    "notes": "课程备注", "recurring_confusions": "反复困惑",
    "effective_explanations": "有效解释", "open_questions": "未解决问题",
}
POINT_FIELDS = {
    "notes": "知识点备注", "confusions": "知识点困惑",
    "effective_explanations": "有效解释", "open_questions": "未解决问题",
}
LOGGER = logging.getLogger(__name__)


def record_classroom_creation(created, kind: str, session_factory) -> None:
    """已有业务 Service 成功返回后，应用层补记本节课堂事件。"""
    if created is None:
        return
    try:
        classroom = ClassroomSessionService(session_factory)
        if kind == "problem":
            classroom.record_problem_created(created.id)
        elif kind == "mistake":
            classroom.record_mistake_created(created.id)
        elif kind == "knowledge_point":
            classroom.record_knowledge_point_created(created.id)
    except Exception:
        LOGGER.exception("课堂新建内容事件记录失败")
        st.warning("内容已保存，但本节课堂活动记录失败；请稍后核对课堂总结。")


def _elapsed_minutes(started_at: datetime) -> int:
    return max(0, int((datetime.now(timezone.utc) - started_at).total_seconds() // 60))


def _generate_summary(classroom, snapshot, courses, points, problems, mistakes) -> None:
    """结束状态已写数据库后才发送恰好一次 AI 总结请求。"""
    try:
        provider = _provider()
        if provider is None:
            st.error("课堂已结束，但 AI 尚未配置；配置后可重新生成总结。")
            return
        context = ContextBuilder(courses, points, problems, mistakes).build_classroom_context(snapshot)
        with st.spinner("正在整理本节课……"):
            summary = summarize_classroom(provider, context)
        classroom.finalize_summary(snapshot.id, summary)
        st.rerun()
    except AIError as error:
        st.error("课堂已结束，但 AI 总结生成失败。" + friendly_ai_error(error))
    except StudyOSError as error:
        st.error(friendly_error(error))


def _show_list(label: str, values: list[str]) -> None:
    if values:
        st.markdown(f"**{label}**")
        for value in values:
            st.markdown(f"- {value}")


def _candidate_default(memory: MemoryService, snapshot, candidate,
                       field_name: str) -> str:
    """预览旧值与新建议的合并文本，让用户编辑最终内容。"""
    if candidate.type == "course":
        record = memory.get_course_memory(snapshot.course_id)
    elif candidate.type == "knowledge_point" and candidate.target_id is not None:
        point = KnowledgePointService(memory._session_factory).get_knowledge_point(
            candidate.target_id)
        if point is None or point.course_id != snapshot.course_id:
            return candidate.content
        record = memory.get_knowledge_point_memory(candidate.target_id)
    else:
        return candidate.content
    old = (getattr(record, field_name) or "") if record is not None else ""
    return old if candidate.content in old else "\n".join(
        part for part in (old, candidate.content) if part)


def _render_memory_candidates(classroom, snapshot) -> None:
    candidates = snapshot.summary.memory_candidates
    if not candidates:
        return
    st.subheader("长期学习记忆建议")
    st.caption("建议默认不写入；勾选、编辑并确认后才保存。")
    memory = MemoryService(classroom._session_factory)
    revision = hashlib.sha256(snapshot.summary.model_dump_json().encode("utf-8")).hexdigest()[:8]
    selected = []
    for index, candidate in enumerate(candidates):
        if candidate_digest(candidate) in snapshot.applied_candidates:
            st.caption(f"建议 {index + 1} · 已保存")
            continue
        if candidate.type == "knowledge_point":
            point = KnowledgePointService(classroom._session_factory).get_knowledge_point(
                candidate.target_id)
            if point is None or point.course_id != snapshot.course_id:
                st.error(f"建议 {index + 1} 的知识点不属于本课程，无法保存。")
                continue
        target = {"course": "课程", "knowledge_point": "知识点", "episode": "学习事件"}[candidate.type]
        st.markdown(f"**建议 {index + 1} · {target}**")
        st.caption("原因：" + candidate.reason)
        if candidate.evidence_keys:
            st.caption("依据：" + "、".join(candidate.evidence_keys))
        if any(word in candidate.content for word in ("已掌握", "完全理解", "熟练掌握")):
            st.warning("这条建议包含掌握程度判断，请谨慎核对。")
        choices = (COURSE_FIELDS if candidate.type == "course" else POINT_FIELDS
                   if candidate.type == "knowledge_point" else None)
        field_name = (st.selectbox(f"建议 {index + 1} 写入位置", list(choices),
                      format_func=lambda value: choices[value],
                      key=f"classroom_candidate_field_{snapshot.id}_{revision}_{index}")
                      if choices else "notes")
        include = st.checkbox("保存这条建议", value=False,
                              key=f"classroom_candidate_select_{snapshot.id}_{revision}_{index}")
        content = st.text_area("最终保存内容", value=_candidate_default(
            memory, snapshot, candidate, field_name),
            key=f"classroom_candidate_text_{snapshot.id}_{revision}_{index}_{field_name}")
        selected.append((index, include, content, field_name))
    submitted = st.button("保存选中的学习记忆", type="primary")
    if submitted:
        if not any(include for _, include, _, _ in selected):
            st.info("请先勾选需要保存的建议。")
            return
        saved = 0
        for index, include, content, field_name in selected:
            if not include:
                continue
            try:
                saved += bool(classroom.apply_memory_candidate(
                    snapshot.id, index, content, field_name))
            except StudyOSError as error:
                st.error(f"建议 {index + 1}：{friendly_error(error)}")
        if saved:
            st.success(f"已保存 {saved} 条学习记忆。")
            st.rerun()


def _render_summary(classroom, snapshot) -> None:
    summary = snapshot.summary
    if summary is None:
        return
    st.subheader("本节课总结")
    st.markdown(summary.session_summary)
    _show_list("今天涉及", summary.topics)
    _show_list("你重点问了", summary.questions_asked)
    _show_list("新记录", summary.new_content)
    _show_list("已理清", summary.resolved_points)
    _show_list("仍未解决", summary.unresolved_points)
    _show_list("错题发现", summary.mistake_findings)
    _show_list("下次建议", summary.next_steps)
    if summary.evidence_keys:
        st.caption("依据：" + "、".join(summary.evidence_keys))
    if summary.limitations:
        st.caption("局限：" + "；".join(summary.limitations))
    _render_memory_candidates(classroom, snapshot)


def render_course_classroom(course, courses, points, problems, mistakes) -> None:
    """课程页只显示当前课堂操作与最近几节课。"""
    classroom = ClassroomSessionService(courses._session_factory)
    active = classroom.get_active_session()
    if active is None:
        if st.button("开始课堂", type="primary", key=f"classroom_start_{course.id}"):
            try:
                classroom.start_session(course.id)
            except StudyOSError as error:
                st.error(friendly_error(error))
            else:
                st.rerun()
    elif active.course_id != course.id:
        st.info(f"当前有一节课堂正在进行：{active.course_name} · 已进行 {_elapsed_minutes(active.started_at)} 分钟。")
        st.button("返回当前课堂", key=f"classroom_return_{course.id}",
                  on_click=open_course, args=(active.course_id,))
        st.caption("请结束当前课堂后再开始新的课堂。")
    else:
        st.success(f"课堂进行中 · {active.started_at.astimezone().strftime('%H:%M')} 开始")
        if active.started_at.astimezone().date() < datetime.now().astimezone().date():
            st.warning("这节课堂从昨天或更早开始，仍未结束；请核对后手动结束。")
        elif _elapsed_minutes(active.started_at) >= 12 * 60:
            st.warning("这节课堂已进行超过 12 小时，仍未结束；请核对后手动结束。")
        count = sum(item["type"] == "ai_question" for item in active.events)
        st.caption(f"已提问 {count} 次 · 新增题目 {sum(item['type'] == 'problem_created' for item in active.events)} 道")
        st.button("拍照问 AI", key=f"classroom_photo_{course.id}",
                  on_click=open_course_ai, args=(course.id,))
        confirm_key = f"classroom_end_confirm_{active.id}"
        if st.button("结束课堂", key=f"classroom_end_{active.id}"):
            st.session_state[confirm_key] = True
        if st.session_state.get(confirm_key):
            st.warning(f"结束“{course.name}”课堂？已进行 {_elapsed_minutes(active.started_at)} 分钟。")
            if st.button("结束并生成总结", type="primary",
                         key=f"classroom_end_confirm_button_{active.id}"):
                ended = classroom.end_session(active.id)
                st.session_state.pop(confirm_key, None)
                st.session_state[f"classroom_view_{course.id}"] = ended.id
                _generate_summary(classroom, ended, courses, points, problems, mistakes)
            if st.button("取消", key=f"classroom_end_cancel_{active.id}"):
                st.session_state.pop(confirm_key, None)
                st.rerun()
    recent = classroom.list_recent_sessions(course.id)
    if not recent:
        return
    with st.expander("最近课堂"):
        for item in recent:
            status = "进行中" if item.active else "已总结" if item.summary else "待总结"
            label = f"{item.started_at.astimezone().strftime('%m-%d %H:%M')} · {item.duration_minutes} 分钟 · {status}"
            if st.button(label, key=f"classroom_recent_{item.id}"):
                st.session_state[f"classroom_view_{course.id}"] = item.id
    selected_id = st.session_state.get(f"classroom_view_{course.id}")
    selected = next((item for item in recent if item.id == selected_id), None)
    if selected is None and recent and not recent[0].active:
        selected = recent[0]
    if selected is None or selected.active:
        return
    if selected.summary is None:
        st.warning("课堂已结束，但 AI 总结尚未生成。")
    else:
        _render_summary(classroom, selected)
    if st.button("重新生成总结", key=f"classroom_retry_summary_{selected.id}"):
        _generate_summary(classroom, selected, courses, points, problems, mistakes)
