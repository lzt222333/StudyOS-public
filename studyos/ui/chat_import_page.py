"""AI 聊天纯文本的解析、预览和人工确认导入界面。"""

import hashlib
import logging

import streamlit as st

from studyos.core.exceptions import StudyOSError
from studyos.importers.chat_text import ChatParseError, ChatParseResult, parse_chat_text
from studyos.ui.messages import friendly_error
from studyos.ui.components import render_empty_state, render_page_header
from studyos.ui.navigation import navigate
from studyos.ui.classroom_page import record_classroom_creation


LOGGER = logging.getLogger(__name__)


def normalize_question_exact(question: str) -> str:
    """只统一行尾和行末空白，不改变题目内部代码与公式。"""

    normalized = question.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in normalized.strip().split("\n"))


def _source_hash(text: str) -> str:
    """标记生成当前预览的原始聊天文本。"""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clear_candidate_state() -> None:
    """重新解析或导入完成时清理旧候选控件状态。"""

    prefixes = ("chat_import_question_", "chat_import_answer_", "chat_import_include_")
    for key in list(st.session_state):
        if key.startswith(prefixes):
            st.session_state.pop(key, None)


def _set_all(version: int, course_id: int, count: int, value: bool) -> None:
    """在候选控件创建前批量设置勾选状态。"""

    for index in range(count):
        st.session_state[f"chat_import_include_{version}_{course_id}_{index}"] = value


def _open_library(course_id: int) -> None:
    """导入完成后打开所选课程的题库。"""

    st.session_state["selected_course_id"] = course_id
    st.session_state["problem_filter_course_all"] = course_id
    st.session_state["problem_search_all"] = ""
    st.session_state.pop("problem_detail_selection_all", None)
    navigate("题库")


def _continue_import() -> None:
    """开始下一段对话，保留课程与公共选项。"""

    st.session_state["chat_import_text"] = ""
    st.session_state.pop("chat_import_preview", None)
    st.session_state.pop("chat_import_source_hash", None)
    st.session_state.pop("chat_import_result", None)
    _clear_candidate_state()


def _render_result() -> None:
    """显示上次逐条导入结果和后续入口。"""

    result = st.session_state.get("chat_import_result")
    if not result:
        return
    st.success(
        f"导入完成：成功 {result['created']}；跳过 {result['skipped']}；失败 {result['failed']}。"
    )
    for message in result["errors"]:
        st.warning(message)
    with st.container(horizontal=True):
        st.button("查看题库", on_click=_open_library, args=(result["course_id"],))
        st.button("继续导入聊天", on_click=_continue_import)


def _render_preview(
    preview: ChatParseResult,
    course_id: int,
    metadata: dict[str, object],
    problem_service,
) -> None:
    """展示可编辑候选，并只在确认后逐条调用题目服务。"""

    st.subheader("候选预览")
    st.caption(
        f"识别消息：{len(preview.messages)} · 候选问答：{len(preview.candidates)} · "
        f"未配对 User：{preview.unpaired_user_count} · "
        f"忽略 System：{preview.ignored_system_count} · "
        f"未配对 Assistant：{preview.unpaired_assistant_count}"
    )
    if not preview.candidates:
        render_empty_state("没有可导入的问答候选", "请检查角色标签并重新解析。")
        return
    st.warning("解析器只按角色配对，不判断内容是否值得进入题库。请取消闲聊、确认性回复及不需要的内容。")

    version = st.session_state["chat_import_version"]
    with st.container(horizontal=True):
        st.button(
            "全选", key="chat_import_select_all",
            on_click=_set_all, args=(version, course_id, len(preview.candidates), True),
        )
        st.button(
            "全不选", key="chat_import_select_none",
            on_click=_set_all, args=(version, course_id, len(preview.candidates), False),
        )

    existing = {
        normalize_question_exact(problem.question)
        for problem in problem_service.list_problems(course_id=course_id)
    }
    batch_seen: set[str] = set()
    selected: list[tuple[int, str, str | None]] = []
    has_empty_selected = False
    for index, candidate in enumerate(preview.candidates):
        with st.expander(f"候选 {index + 1} · {candidate.question.splitlines()[0][:65]}"):
            question = st.text_area(
                "题目", value=candidate.question, height=160,
                key=f"chat_import_question_{version}_{index}", persist_state="session",
            )
            answer = st.text_area(
                "答案（可选）", value=candidate.answer or "", height=200,
                key=f"chat_import_answer_{version}_{index}", persist_state="session",
            )
            normalized = normalize_question_exact(question)
            existing_duplicate = bool(normalized) and normalized in existing
            batch_duplicate = bool(normalized) and normalized in batch_seen
            if existing_duplicate:
                st.warning("可能重复：当前课程已有完全相同的题目。")
            if batch_duplicate:
                st.warning("批次内重复：前面的候选已有完全相同的题目。")
            if not normalized:
                st.error("题目不能为空。")
            include = st.checkbox(
                "导入这一条",
                value=bool(normalized) and not existing_duplicate and not batch_duplicate,
                key=f"chat_import_include_{version}_{course_id}_{index}",
                persist_state="session",
            )
            if include:
                if not normalized:
                    has_empty_selected = True
                else:
                    selected.append((index, question, answer.strip() or None))
            if normalized:
                batch_seen.add(normalized)

    if st.button("导入选中的内容", type="primary", key="chat_import_confirm"):
        if has_empty_selected:
            st.error("题目不能为空。请修改题目或取消该候选。")
            return
        if not selected:
            st.error("没有选中需要导入的内容。")
            return
        # 先消费预览，刷新页面不会重放已经确认的批次。
        st.session_state.pop("chat_import_preview", None)
        st.session_state.pop("chat_import_source_hash", None)
        created = failed = 0
        errors: list[str] = []
        for index, question, answer in selected:
            try:
                problem = problem_service.create_problem(
                    course_id=course_id, question=question, answer=answer, **metadata
                )
                record_classroom_creation(problem, "problem", problem_service._session_factory)
                created += 1
            except StudyOSError as error:
                LOGGER.exception("聊天候选 %s 导入失败", index + 1)
                errors.append(f"候选 {index + 1}：{friendly_error(error)}")
                failed += 1
            except Exception:
                LOGGER.exception("聊天候选 %s 导入失败", index + 1)
                errors.append(f"候选 {index + 1}：导入失败，请查看启动终端中的日志。")
                failed += 1
        st.session_state["chat_import_result"] = {
            "created": created,
            "skipped": len(preview.candidates) - len(selected),
            "failed": failed,
            "errors": errors,
            "course_id": course_id,
        }
        st.rerun()


def render_chat_import(course_service, point_service, problem_service) -> None:
    """全局聊天导入入口；原文只保留在当前 Streamlit Session。"""

    render_page_header("AI 聊天记录导入", "将 AI 对话解析为可审阅的题目候选。")
    courses = {course.id: course for course in course_service.list_courses()}
    if not courses:
        render_empty_state("还没有课程", "请创建课程或导入课表后再导入聊天。")
        return
    if st.session_state.get("chat_import_course_id") not in courses:
        recent = st.session_state.get("selected_course_id")
        st.session_state["chat_import_course_id"] = recent if recent in courses else next(iter(courses))
    current_course_id = st.session_state["chat_import_course_id"]
    st.caption(f"导入到：{courses[current_course_id].name}")
    with st.popover("切换课程"):
        course_id = st.selectbox(
            "课程 *", list(courses), format_func=lambda value: courses[value].name,
            key="chat_import_course_id", persist_state="session",
        )
    st.session_state["selected_course_id"] = course_id

    points = {point.id: point for point in point_service.list_knowledge_points(course_id=course_id)}
    if st.session_state.get("chat_import_knowledge_id") not in points:
        st.session_state["chat_import_knowledge_id"] = None
    knowledge_id = st.selectbox(
        "知识点（可选）", [None, *points],
        format_func=lambda value: "不关联知识点" if value is None else points[value].name,
        key="chat_import_knowledge_id", disabled=not points,
        placeholder="不关联知识点", persist_state="session",
    )
    if not points:
        st.caption("该课程暂无知识点，仍可导入聊天。")
    with st.expander("更多选项"):
        chapter = st.text_input("章节", key="chat_import_chapter", persist_state="session")
        difficulty = st.selectbox(
            "难度", [1, 2, 3, 4, 5], index=2,
            key="chat_import_difficulty", persist_state="session",
        )
        source = st.text_input(
            "来源", value="AI 聊天记录", key="chat_import_source", persist_state="session",
        )
    metadata: dict[str, object] = {
        "knowledge_point_id": knowledge_id,
        "chapter": chapter or None,
        "difficulty": difficulty,
        "source": source or None,
    }

    text = st.text_area(
        "聊天记录", height=360,
        placeholder="User:\n为什么电流源置零以后是开路？\n\nAssistant:\n因为理想电流源……",
        key="chat_import_text", persist_state="session",
    )
    if st.button("解析聊天记录", type="primary", key="chat_import_parse"):
        try:
            parsed = parse_chat_text(text)
        except ChatParseError as error:
            st.session_state.pop("chat_import_preview", None)
            st.session_state.pop("chat_import_source_hash", None)
            st.error(str(error))
        else:
            _clear_candidate_state()
            st.session_state["chat_import_version"] = st.session_state.get("chat_import_version", 0) + 1
            st.session_state["chat_import_preview"] = parsed
            st.session_state["chat_import_source_hash"] = _source_hash(text)
            st.session_state.pop("chat_import_result", None)

    _render_result()
    preview = st.session_state.get("chat_import_preview")
    if preview is None:
        return
    if st.session_state.get("chat_import_source_hash") != _source_hash(text):
        st.error("聊天内容已经改变，请重新解析。")
        return
    _render_preview(preview, course_id, metadata, problem_service)
