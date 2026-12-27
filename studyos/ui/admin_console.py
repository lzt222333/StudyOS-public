"""StudyOS 的桌面管理与调试入口。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

import streamlit as st
from sqlalchemy import func, select

from studyos.ai.config import load_ai_settings
from studyos.ai.context import ContextBuilder
from studyos.ai.conversation_context import ConversationContextBuilder
from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.prompts import ASK_INSTRUCTIONS, context_text
from studyos.ai.types import AIRequest
from studyos.core.config import get_attachment_path
from studyos.core.exceptions import StudyOSError
from studyos.database.models import (
    Course, CourseMemory, KnowledgePoint, KnowledgePointMemory, LearnerProfile,
    LearningEpisode, Mistake, Problem, StudySession, Conversation,
)
from studyos.services.classroom_session_service import ClassroomSessionService
from studyos.services.course_service import CourseService
from studyos.services.conversation_service import ConversationService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.ui.remote_auth import render_login_gate, render_logout_button


PAGES = ("概览", "数据", "AI 调试", "系统")
ENTITIES = ("课程", "知识点", "题目", "错题", "对话", "学习记忆", "课堂记录")
TABLES = (Course, KnowledgePoint, Problem, Mistake, LearnerProfile,
          CourseMemory, KnowledgePointMemory, LearningEpisode, StudySession)


def _fmt(value: object) -> str:
    return str(value) if value is not None else "—"


def _counts(factory) -> dict[str, int]:
    """只读统计，避免管理首页触发数据写入。"""
    with factory() as session:
        return {model.__tablename__: session.scalar(select(func.count()).select_from(model))
                for model in TABLES}


def _database_path(factory) -> Path:
    """从当前服务连接获取数据库路径，测试时指向临时文件。"""
    return Path(factory.kw["bind"].url.database)


def _api_status() -> str:
    """只在健康端点确实回应时报告可用。"""
    token = os.environ.get("STUDYOS_API_TOKEN")
    if not token:
        return "未验证（缺少本机 Token）"
    try:
        request = Request("http://127.0.0.1:8765/api/v1/status",
                          headers={"Authorization": f"Bearer {token}"})
        with urlopen(request, timeout=0.6) as response:
            payload = json.load(response)
            return "可用" if response.status == 200 and payload.get("service") == "available" else "未确认"
    except (OSError, URLError, ValueError, AttributeError):
        return "未运行或不可达"


def _sidebar() -> str:
    requested = st.query_params.get("page")
    if requested and requested not in PAGES:
        st.query_params.clear()
        requested = None
    if requested in PAGES:
        st.session_state["admin_page"] = requested
    st.session_state.setdefault("admin_page", "概览")
    with st.sidebar:
        st.title("StudyOS Admin")
        for page in PAGES:
            if st.button(page, key=f"admin_nav_{page}", width="stretch"):
                st.session_state["admin_page"] = page
                st.query_params["page"] = page
        st.divider()
        st.caption("StudyOS Admin · v0.1")
        render_logout_button()
    return st.session_state["admin_page"]


def _status_rows(factory, classroom: ClassroomSessionService) -> list[dict[str, str]]:
    settings = load_ai_settings()
    db = _database_path(factory)
    active = classroom.get_active_session()
    return [
        {"系统": "Database", "状态": "正常" if db.is_file() else "文件不存在"},
        {"系统": "AI Provider", "状态": f"{settings.provider_label} / {settings.model or '未设置模型'} · "
         f"{'已配置' if settings.ready else '未配置'}"},
        {"系统": "API", "状态": _api_status()},
        {"系统": "Active Classroom", "状态":
         f"{active.course_name} · 进行中" if active else "无"},
    ]


def render_overview(factory, classroom: ClassroomSessionService) -> None:
    st.header("概览")
    st.caption("StudyOS Admin · 系统状态与数据摘要")
    st.subheader("系统")
    st.dataframe(_status_rows(factory, classroom), hide_index=True, width="stretch")
    counts = _counts(factory)
    st.subheader("数据")
    st.dataframe([
        {"数据": "Courses", "数量": counts["courses"]},
        {"数据": "Knowledge Points", "数量": counts["knowledge_points"]},
        {"数据": "Problems", "数量": counts["problems"]},
        {"数据": "Mistakes", "数量": counts["mistakes"]},
        {"数据": "Memories", "数量": counts["learner_profiles"] +
         counts["course_memories"] + counts["knowledge_point_memories"]},
        {"数据": "Learning Episodes", "数量": counts["learning_episodes"]},
        {"数据": "Sessions", "数量": counts["study_sessions"]},
    ], hide_index=True, width="stretch")


def _course_form(service: CourseService, course: Course | None = None) -> None:
    """低频课程写入藏在展开区，删除仅出现在详情末尾。"""
    suffix = course.id if course else "new"
    with st.form(f"admin_course_form_{suffix}"):
        name = st.text_input("名称", value=course.name if course else "")
        semester = st.text_input("学期", value=course.semester or "" if course else "")
        language = st.selectbox("语言", ["zh", "en", "ru", "mixed"],
                                index=["zh", "en", "ru", "mixed"].index(
                                    course.language if course else "zh"))
        code = st.text_input("代码", value=course.code or "" if course else "")
        teacher = st.text_input("教师", value=course.teacher or "" if course else "")
        description = st.text_area("说明", value=course.description or "" if course else "")
        submitted = st.form_submit_button("保存课程")
    if submitted:
        fields = dict(name=name, semester=semester, language=language, code=code,
                      teacher=teacher, description=description)
        try:
            if course:
                service.update_course(course.id, **fields)
            else:
                service.create_course(**fields)
            st.rerun()
        except StudyOSError as error:
            st.error(str(error))


def _table(rows: list[dict]) -> None:
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("暂无记录")


def _course_detail(course: Course, services) -> None:
    courses, points, problems, mistakes, memory, classroom = services
    st.subheader(course.name)
    st.caption(f"ID {course.id} · {_fmt(course.semester)} · {course.language}")
    section = st.selectbox("课程内容", ["基本信息", "知识点", "题目", "错题", "课堂记录"],
                           key="admin_course_section")
    if section == "基本信息":
        st.text(course.description or "暂无说明")
        with st.expander("编辑课程"):
            _course_form(courses, course)
        st.divider()
        with st.expander("删除课程"):
            st.caption("被知识点、题目或学习记录引用的课程可能无法删除。")
            confirm = st.checkbox(f"确认删除「{course.name}」", key=f"admin_course_confirm_{course.id}")
            if st.button("删除课程", disabled=not confirm):
                try:
                    courses.delete_course(course.id)
                    st.rerun()
                except StudyOSError as error:
                    st.error(str(error))
    elif section == "知识点":
        _table(_point_rows(points.list_knowledge_points(course_id=course.id), {course.id: course.name}))
    elif section == "题目":
        _table(_problem_rows(problems.list_problems(course_id=course.id), {course.id: course.name}))
    elif section == "错题":
        _table(_mistake_rows(mistakes.list_mistakes(course_id=course.id), {course.id: course.name}))
    else:
        _table(_session_rows(classroom.list_recent_sessions(course.id, limit=100)))


def _point_rows(items, names) -> list[dict]:
    return [{"ID": item.id, "课程": names.get(item.course_id, item.course_id),
             "章节": _fmt(item.chapter), "名称": item.name,
             "重要度": item.importance, "掌握度": item.mastery,
             "上次复习": _fmt(item.last_review)} for item in items]


def _problem_rows(items, names) -> list[dict]:
    return [{"ID": item.id, "课程": names.get(item.course_id, item.course_id),
             "章节": _fmt(item.chapter), "知识点 ID": _fmt(item.knowledge_point_id),
             "题目": item.question[:140], "创建时间": _fmt(item.created_at)} for item in items]


def _mistake_rows(items, names) -> list[dict]:
    return [{"ID": item.id, "课程": names.get(item.problem.course_id, item.problem.course_id),
             "题目 ID": item.problem_id, "错误类型": _fmt(item.mistake_type),
             "已解决": item.resolved, "创建时间": _fmt(item.created_at)} for item in items]


def _session_rows(items) -> list[dict]:
    return [{"ID": item.id, "课程": item.course_name, "开始": _fmt(item.started_at),
             "结束": _fmt(item.ended_at), "时长（分钟）": item.duration_minutes,
             "总结": "有" if item.summary else "无"} for item in items]


def _entity_form(entity: str, record, services, all_courses: list[Course]) -> None:
    """仅在用户展开维护区时展示实体编辑表单。"""
    _, points, problems, mistakes, _, _ = services
    existing = record is not None
    if not all_courses:
        st.caption("请先添加课程。")
        return
    with st.form(f"admin_{entity}_{record.id if existing else 'new'}"):
        if entity == "知识点":
            course_id = record.course_id if existing else st.selectbox(
                "课程", [item.id for item in all_courses],
                format_func=lambda value: next(item.name for item in all_courses if item.id == value))
            name = st.text_input("名称", value=record.name if existing else "")
            chapter = st.text_input("章节", value=record.chapter or "" if existing else "")
            description = st.text_area("说明", value=record.description or "" if existing else "")
            importance = st.slider("重要度", 1, 5, record.importance if existing else 3)
            mastery = st.slider("掌握度", 0, 100, record.mastery if existing else 0)
            values = dict(name=name, chapter=chapter, description=description,
                          importance=importance, mastery=mastery)
        elif entity == "题目":
            course_id = record.course_id if existing else st.selectbox(
                "课程", [item.id for item in all_courses],
                format_func=lambda value: next(item.name for item in all_courses if item.id == value))
            available = points.list_knowledge_points(course_id=course_id)
            point_ids = [None, *[item.id for item in available]]
            point_id = st.selectbox("知识点", point_ids,
                                    index=point_ids.index(record.knowledge_point_id) if existing and record.knowledge_point_id in point_ids else 0,
                                    format_func=lambda value: "无" if value is None else next(item.name for item in available if item.id == value))
            chapter = st.text_input("章节", value=record.chapter or "" if existing else "")
            question = st.text_area("题目", value=record.question if existing else "")
            answer = st.text_area("答案", value=record.answer or "" if existing else "")
            difficulty = st.slider("难度", 1, 5, record.difficulty if existing else 3)
            values = dict(knowledge_point_id=point_id, chapter=chapter, question=question,
                          answer=answer, difficulty=difficulty)
        else:
            if existing:
                problem_id = record.problem_id
                st.caption(f"题目 #{problem_id}")
            else:
                available = problems.list_problems()
                if not available:
                    st.caption("请先添加题目。")
                    return
                problem_id = st.selectbox("题目 ID", [item.id for item in available],
                                          format_func=lambda value: f"#{value}")
            my_answer = st.text_area("我的答案", value=record.my_answer or "" if existing else "")
            correct_answer = st.text_area("正确答案", value=record.correct_answer or "" if existing else "")
            mistake_type = st.text_input("错误类型", value=record.mistake_type or "" if existing else "")
            mistake_reason = st.text_area("错误原因", value=record.mistake_reason or "" if existing else "")
            values = dict(my_answer=my_answer, correct_answer=correct_answer,
                          mistake_type=mistake_type, mistake_reason=mistake_reason)
            if existing:
                values["resolved"] = st.checkbox("已解决", value=record.resolved)
        submitted = st.form_submit_button("保存")
    if submitted:
        try:
            if entity == "知识点":
                (points.update_knowledge_point(record.id, **values) if existing
                 else points.create_knowledge_point(course_id, **values))
            elif entity == "题目":
                (problems.update_problem(record.id, **values) if existing
                 else problems.create_problem(course_id, **values))
            else:
                (mistakes.update_mistake(record.id, **values) if existing
                 else mistakes.create_mistake(problem_id, **values))
            st.rerun()
        except StudyOSError as error:
            st.error(str(error))


def _entity_delete(entity: str, record, services) -> None:
    """危险动作位于详情末尾且必须明确确认。"""
    _, points, problems, mistakes, _, _ = services
    st.divider()
    with st.expander(f"删除{entity}"):
        confirm = st.checkbox(f"确认删除 {entity} #{record.id}", key=f"admin_delete_confirm_{entity}_{record.id}")
        if st.button("确认删除", key=f"admin_delete_{entity}_{record.id}", disabled=not confirm):
            try:
                if entity == "知识点":
                    points.delete_knowledge_point(record.id)
                elif entity == "题目":
                    problems.delete_problem(record.id)
                else:
                    mistakes.delete_mistake(record.id)
                st.rerun()
            except StudyOSError as error:
                st.error(str(error))


def _memory_inspector(factory, memory: MemoryService, courses: list[Course]) -> None:
    with factory() as session:
        profile = session.get(LearnerProfile, 1)
        course_records = session.scalars(select(CourseMemory).order_by(CourseMemory.updated_at.desc())).all()
        point_records = session.scalars(select(KnowledgePointMemory).order_by(KnowledgePointMemory.updated_at.desc())).all()
        episodes = session.scalars(select(LearningEpisode).order_by(LearningEpisode.occurred_at.desc()).limit(100)).all()
        rows = ([{"范围": "全局", "对象 ID": 1, "摘要": profile.summary or "", "更新时间": _fmt(profile.updated_at)}]
                if profile else [])
        rows += [{"范围": "课程", "对象 ID": item.course_id, "摘要": item.summary or "",
                  "更新时间": _fmt(item.updated_at)} for item in course_records]
        rows += [{"范围": "知识点", "对象 ID": item.knowledge_point_id,
                  "摘要": item.understood or item.confusions or "",
                  "更新时间": _fmt(item.updated_at)} for item in point_records]
        rows += [{"范围": "学习事件", "对象 ID": item.id, "摘要": item.summary,
                  "更新时间": _fmt(item.updated_at)} for item in episodes]
    search = st.text_input("搜索记忆", key="admin_memory_search")
    _table([row for row in rows if search.casefold() in str(row).casefold()])
    with st.expander("人工修正全局画像"):
        current = memory.get_learner_profile()
        with st.form("admin_memory_profile"):
            summary = st.text_area("摘要", value=current.summary or "" if current else "")
            save = st.form_submit_button("保存修正")
        if save:
            try:
                memory.upsert_learner_profile(summary=summary)
                st.rerun()
            except StudyOSError as error:
                st.error(str(error))
    if courses:
        with st.expander("人工修正课程记忆"):
            course_id = st.selectbox("课程", [item.id for item in courses],
                                     format_func=lambda value: next(item.name for item in courses if item.id == value),
                                     key="admin_memory_course")
            current = memory.get_course_memory(course_id)
            with st.form(f"admin_course_memory_{course_id}"):
                summary = st.text_area("摘要", value=current.summary or "" if current else "")
                save = st.form_submit_button("保存修正")
            if save:
                try:
                    memory.upsert_course_memory(course_id, summary=summary)
                    st.rerun()
                except StudyOSError as error:
                    st.error(str(error))
    with factory() as session:
        point_options = list(session.execute(select(KnowledgePoint.id, KnowledgePoint.name)
                                             .order_by(KnowledgePoint.id)).all())
    if point_options:
        with st.expander("人工修正知识点记忆"):
            names = dict(point_options)
            point_id = st.selectbox("知识点", list(names),
                                    format_func=lambda value: f"#{value} · {names[value]}",
                                    key="admin_memory_point")
            current = memory.get_knowledge_point_memory(point_id)
            with st.form(f"admin_point_memory_{point_id}"):
                understood = st.text_area("已理解", value=current.understood or "" if current else "")
                confusions = st.text_area("困惑", value=current.confusions or "" if current else "")
                save = st.form_submit_button("保存修正")
            if save:
                try:
                    memory.upsert_knowledge_point_memory(point_id, understood=understood,
                                                         confusions=confusions)
                    st.rerun()
                except StudyOSError as error:
                    st.error(str(error))


def _classroom_inspector(factory, classroom: ClassroomSessionService) -> None:
    with factory() as session:
        ids = session.scalars(select(Course.id)).all()
    rows = [record for course_id in ids for record in classroom.list_recent_sessions(course_id, limit=100)]
    rows.sort(key=lambda item: item.started_at, reverse=True)
    _table(_session_rows(rows))
    active = classroom.get_active_session()
    if active:
        st.divider()
        with st.expander("管理员恢复：结束异常课堂"):
            started = active.started_at if active.started_at.tzinfo else active.started_at.replace(tzinfo=timezone.utc)
            hours = (datetime.now(timezone.utc) - started).total_seconds() / 3600
            st.caption(f"{active.course_name} 已持续 {hours:.1f} 小时。")
            confirm = st.checkbox(f"确认结束课堂 #{active.id}")
            if st.button("管理员结束", disabled=not confirm):
                classroom.end_session(active.id)
                st.rerun()


def render_data(services) -> None:
    courses, points, problems, mistakes, memory, classroom = services
    st.header("数据")
    entity = st.selectbox("数据类型", ENTITIES, key="admin_entity")
    all_courses = courses.list_courses()
    names = {item.id: item.name for item in all_courses}
    if entity == "课程":
        search = st.text_input("搜索课程", key="admin_course_search")
        filtered = [item for item in all_courses if search.casefold() in item.name.casefold()]
        _table([{"ID": item.id, "名称": item.name, "学期": _fmt(item.semester),
                 "语言": item.language, "更新时间": _fmt(item.updated_at)} for item in filtered])
        with st.expander("添加课程"):
            _course_form(courses)
        if filtered:
            selected = st.selectbox("打开课程详情", filtered, format_func=lambda item: item.name,
                                    key="admin_selected_course")
            _course_detail(selected, services)
    elif entity in ("知识点", "题目", "错题"):
        course_id = st.selectbox("课程筛选", [None, *names],
                                 format_func=lambda value: "全部课程" if value is None else names[value],
                                 key=f"admin_filter_{entity}")
        search = st.text_input("搜索", key=f"admin_search_{entity}")
        if entity == "知识点":
            records = [item for item in points.list_knowledge_points(course_id=course_id)
                       if search.casefold() in f"{item.name} {item.chapter or ''}".casefold()]
            rows = _point_rows(records, names)
        elif entity == "题目":
            records = problems.list_problems(course_id=course_id, search=search or None)
            rows = _problem_rows(records, names)
        else:
            records = mistakes.list_mistakes(course_id=course_id, search=search or None)
            rows = _mistake_rows(records, names)
        _table(rows)
        with st.expander(f"添加{entity}"):
            _entity_form(entity, None, services, all_courses)
        if records:
            selected = st.selectbox("打开详情", records,
                                    format_func=lambda item: f"#{item.id} · {next((str(v) for v in vars(item).values() if isinstance(v, str) and v), '')[:60]}",
                                    key=f"admin_detail_{entity}")
            st.json({key: value for key, value in vars(selected).items()
                     if not key.startswith("_") and key not in {"result", "file_path"}}, expanded=False)
            with st.expander(f"编辑{entity}"):
                _entity_form(entity, selected, services, all_courses)
            _entity_delete(entity, selected, services)
    elif entity == "对话":
        conversation_service = ConversationService(courses._session_factory)
        search = st.text_input("搜索对话标题或正文", key="admin_conversation_search")
        records = conversation_service.list(query=search, limit=100)
        _table([{"标题": item.title, "课程": names.get(item.course_id, "未分类"),
                 "创建时间": _fmt(item.created_at), "更新时间": _fmt(item.updated_at)}
                for item in records])
        if records:
            selected = st.selectbox("查看对话", records,
                                    format_func=lambda item: item.title,
                                    key="admin_conversation_detail")
            messages, has_more = conversation_service.messages(selected.id, limit=100)
            st.caption("最近 100 条消息" + ("；更早内容请从 Android 历史中查看" if has_more else ""))
            _table([{"角色": item.role, "内容": item.content,
                     "图片": len(item.attachments), "时间": _fmt(item.created_at)}
                    for item in messages])
            st.subheader("对话摘要")
            st.text(selected.summary or "尚未生成")
            st.subheader("整理候选")
            _table([{"类型": item.insight_type, "内容": item.content,
                     "状态": item.status, "证据消息": item.evidence_message_ids}
                    for item in conversation_service.insights(selected.id)])
    elif entity == "学习记忆":
        _memory_inspector(courses._session_factory, memory, all_courses)
    else:
        _classroom_inspector(courses._session_factory, classroom)


def render_ai_debug(services) -> None:
    courses, points, problems, mistakes, memory, classroom = services
    st.header("AI 调试")
    settings = load_ai_settings()
    st.subheader("Provider")
    _table([{"Provider": settings.provider_label, "模型": settings.model or "未设置",
             "状态": "已配置" if settings.ready else "未配置"}])
    st.subheader("Context Inspector")
    scope = st.selectbox("范围", ["Global", "Course", "Problem", "Mistake", "Session", "Conversation"])
    selected_id = None
    if scope != "Global":
        with courses._session_factory() as session:
            model = {"Course": Course, "Problem": Problem, "Mistake": Mistake,
                     "Session": StudySession, "Conversation": Conversation}[scope]
            ids = list(session.scalars(select(model.id).order_by(model.id.desc()).limit(100)))
        if not ids:
            st.caption("没有可检查的对象")
            return
        selected_id = st.selectbox("对象 ID", ids)
    if st.button("构建 Context"):
        builder = ContextBuilder(courses, points, problems, mistakes, memory)
        try:
            if scope == "Global":
                pack = builder.build_global_context()
            elif scope == "Course":
                pack = builder.build_course_context(selected_id)
            elif scope == "Problem":
                pack = builder.build_problem_context(selected_id)
            elif scope == "Mistake":
                pack = builder.build_mistake_context(selected_id)
            elif scope == "Conversation":
                service = ConversationService(courses._session_factory)
                messages, _ = service.messages(selected_id, limit=100)
                current = next((item for item in reversed(messages) if item.role == "user"), None)
                if current is None:
                    st.caption("这段对话没有用户消息。")
                    return
                request = ConversationContextBuilder(service, builder).build(selected_id, current)
                pack = request.context
                st.session_state["admin_conversation_debug"] = {
                    "summary": service.get(selected_id).summary,
                    "recent_messages": request.history,
                    "truncated": pack.truncated,
                }
            else:
                snapshot = classroom.get_session(selected_id)
                if snapshot is None:
                    st.error("不是有效的课堂记录。")
                    return
                pack = builder.build_classroom_context(snapshot)
            st.session_state["admin_context"] = pack.model_dump(exclude={"images"})
        except StudyOSError as error:
            st.error(str(error))
    payload = st.session_state.get("admin_context")
    if scope == "Conversation" and st.session_state.get("admin_conversation_debug"):
        st.subheader("Conversation Context")
        st.json(st.session_state["admin_conversation_debug"])
    if payload:
        items = payload["items"]
        _table([{"Evidence Key": item["key"], "类别": item["kind"],
                 "标签": item["label"]} for item in items])
        st.caption(f"Truncation: {payload['truncated']} · Facts: {sum(item['kind'] == 'fact' for item in items)} · Memory: {sum(item['kind'] == 'memory' for item in items)}")
        with st.expander("高级信息 · Context / Prompt Preview"):
            from studyos.ai.types import AIContextPack
            pack = AIContextPack.model_validate(payload)
            safe_pack = pack.model_copy(deep=True)
            for item in safe_pack.items:
                item.data = {key: "[内容已隐藏]" for key in item.data}
                item.label = "[内容已隐藏]"
            st.code(ASK_INSTRUCTIONS, language=None)
            st.code(context_text(safe_pack), language="json")
    with st.expander("Provider Test"):
        if st.button("运行 Fake Provider 测试"):
            from studyos.ai.types import AIContextPack
            pack = AIContextPack.model_validate(payload) if payload else AIContextPack(scope="global", items=[])
            result = FakeAIProvider().generate_text(
                AIRequest(instructions=ASK_INSTRUCTIONS, prompt="连通测试", context=pack))
            st.success(f"{result.provider} · {result.model} · {result.text}")
        st.caption("真实 Provider 测试会产生 API 调用；此管理界面当前不自动发起。")


def render_system(services) -> None:
    courses, points, problems, mistakes, memory, classroom = services
    st.header("系统")
    st.subheader("运行状态")
    _table(_status_rows(courses._session_factory, classroom))
    db = _database_path(courses._session_factory)
    attachments = get_attachment_path()
    st.subheader("数据库")
    _table([{"项目": "数据库文件", "值": "存在" if db.is_file() else "不存在"},
            {"项目": "大小", "值": f"{db.stat().st_size:,} bytes" if db.is_file() else "—"},
            {"项目": "附件目录", "值": "存在" if attachments.is_dir() else "不存在"}])
    with st.expander("导入"):
        import_choice = st.selectbox("导入类型", ["课表", "AI 聊天记录", "Memory Seed"])
        if import_choice == "课表":
            from studyos.ui.app import render_timetable_import
            render_timetable_import(courses)
        elif import_choice == "AI 聊天记录":
            from studyos.ui.chat_import_page import render_chat_import
            render_chat_import(courses, points, problems)
        else:
            from studyos.ui.memory_page import _seed_tab
            _seed_tab(courses, points, memory)
    st.caption("备份与日志：当前没有经过验证的后台服务，因此不提供网页操作。")


def render_admin_console(course_service=None, knowledge_point_service=None,
                         problem_service=None, mistake_service=None) -> None:
    st.set_page_config(page_title="StudyOS Admin", layout="wide")
    if not render_login_gate():
        return
    courses = course_service or CourseService()
    points = knowledge_point_service or KnowledgePointService()
    problems = problem_service or ProblemService()
    mistakes = mistake_service or MistakeService()
    memory = MemoryService(courses._session_factory)
    classroom = ClassroomSessionService(courses._session_factory)
    services = (courses, points, problems, mistakes, memory, classroom)
    page = _sidebar()
    try:
        if page == "概览":
            render_overview(courses._session_factory, classroom)
        elif page == "数据":
            render_data(services)
        elif page == "AI 调试":
            render_ai_debug(services)
        else:
            render_system(services)
    except StudyOSError as error:
        st.error(str(error))
