"""StudyOS 简洁本地图形界面。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
import logging
import math
import re
from pathlib import Path
import sys

import pandas as pd
import streamlit as st


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from studyos.core.exceptions import StudyOSError
from studyos.ui.messages import friendly_error
from studyos.database.models import Course, KnowledgePoint, Problem
from studyos.importers.timetable_docx import (
    CourseImportCandidate,
    TimetableParseError,
    course_identity_key,
    normalize_course_name,
    normalize_semester,
    parse_timetable_docx,
)
from studyos.services.course_service import ALLOWED_LANGUAGES, CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService
from studyos.ui.problem_images import render_problem_images
from studyos.ui.mistake_page import render_mistakes
from studyos.ui.quick_capture_page import render_quick_capture
from studyos.ui.chat_import_page import render_chat_import
from studyos.ui.capture_launcher import render_capture_launcher
from studyos.ui.navigation import GLOBAL_PAGES, navigate, open_course, render_navigation
from studyos.ui.components import confirm_delete, render_empty_state, render_page_header
from studyos.ui.course_workspace import render_course_workspace
from studyos.ui.classroom_page import record_classroom_creation
from studyos.ui.remote_auth import render_login_gate
from studyos.ui.ai_page import render_ai_page, render_problem_ai
from studyos.ui.memory_page import render_memory_page
from studyos.services.memory_service import MemoryService


LOGGER = logging.getLogger(__name__)
LANGUAGE_OPTIONS = ("zh", "en", "ru", "mixed")
LANGUAGE_LABELS = {"zh": "中文", "ru": "俄语", "en": "英语", "mixed": "混合"}
NAVIGATION_PAGES = GLOBAL_PAGES
DIFFICULTY_LABELS = {
    1: "1 - 很简单",
    2: "2 - 简单",
    3: "3 - 普通",
    4: "4 - 困难",
    5: "5 - 很困难",
}


@dataclass(frozen=True, slots=True)
class CourseImportResult:
    """一次确认导入的逐项结果。"""

    created: tuple[str, ...]
    skipped: tuple[str, ...]
    failed: tuple[tuple[str, str], ...]


def course_label(course: Course) -> str:
    """返回适合选择框显示的课程标签。"""

    return f"{course.name} (ID: {course.id})"


def knowledge_point_label(knowledge_point: KnowledgePoint) -> str:
    """返回适合选择框显示的知识点标签。"""

    return f"{knowledge_point.name} (ID: {knowledge_point.id})"


def problem_preview(question: str, maximum_length: int = 80) -> str:
    """返回适合题目列表和选择框显示的单行预览。"""

    normalized = " ".join(question.split())
    if len(normalized) <= maximum_length:
        return normalized
    return f"{normalized[:maximum_length]}..."


def problem_label(problem: Problem) -> str:
    """返回包含主键的题目选择标签。"""

    return f"#{problem.id} {problem_preview(problem.question, 50)}"


def course_table_rows(courses: Sequence[Course]) -> list[dict[str, object]]:
    """将课程模型转换为界面表格数据。"""

    return [
        {
            "课程名称": course.name,
            "课程代码": course.code or "",
            "教师": _teacher_summary(course.teacher),
            "语言": LANGUAGE_LABELS.get(course.language, course.language),
            "学期": course.semester or "",
        }
        for course in courses
    ]


def _teacher_summary(teachers: str | None) -> str:
    """列表只显示首位教师；编辑表单仍保留完整文本。"""

    names = [name.strip() for name in re.split(r"[,，、;；]", teachers or "") if name.strip()]
    return f"{names[0]}等 {len(names)} 人" if len(names) > 1 else (names[0] if names else "")


def _management_course_labels(courses: Sequence[Course]) -> dict[int, str]:
    """用课程信息与顺序区分同名项，不在管理界面展示数据库 ID。"""

    labels: dict[int, str] = {}
    seen: dict[str, int] = {}
    for course in courses:
        base = course.name + (f" · {course.semester}" if course.semester else "")
        seen[base] = seen.get(base, 0) + 1
        labels[course.id] = base if seen[base] == 1 else f"{base}（同名课程 {seen[base]}）"
    return labels


def knowledge_point_table_rows(
    knowledge_points: Sequence[KnowledgePoint],
) -> list[dict[str, object]]:
    """将知识点模型转换为界面表格数据。"""

    return [
        {
            "名称": knowledge_point.name,
            "章节": knowledge_point.chapter or "",
            "重要程度": knowledge_point.importance,
            "掌握度": knowledge_point.mastery,
            "ID": knowledge_point.id,
        }
        for knowledge_point in knowledge_points
    ]


def problem_table_rows(problems: Sequence[Problem]) -> list[dict[str, object]]:
    """将题目模型转换为简洁列表数据。"""

    return [
        {
            "题目": problem_preview(problem.question),
            "知识点": (
                problem.knowledge_point.name
                if problem.knowledge_point is not None
                else "未关联"
            ),
            "章节": problem.chapter or "",
            "难度": DIFFICULTY_LABELS[problem.difficulty],
            "图片": len(problem.attachments),
            "来源": problem.source or "",
            "ID": problem.id,
        }
        for problem in problems
    ]


def average_mastery(knowledge_points: Sequence[KnowledgePoint]) -> float | None:
    """计算知识点平均掌握度，空列表返回空值。"""

    if not knowledge_points:
        return None
    return sum(point.mastery for point in knowledge_points) / len(knowledge_points)


def _cell_text(value: object) -> str:
    """将表格单元格值安全转换为去除首尾空格的文本。"""

    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value).strip()


def build_course_import_rows(
    candidates: Sequence[CourseImportCandidate],
    existing_courses: Sequence[Course],
) -> list[dict[str, object]]:
    """为候选课程标注数据库重复状态和默认勾选状态。"""

    existing_by_key = {
        course_identity_key(course.name, course.semester): course
        for course in existing_courses
    }
    rows: list[dict[str, object]] = []
    for candidate in candidates:
        existing = existing_by_key.get(
            course_identity_key(candidate.name, candidate.semester)
        )
        already_exists = existing is not None
        rows.append(
            {
                "导入?": not already_exists,
                "课程名称": candidate.name,
                "教师": candidate.teacher or "",
                "语言": existing.language if existing is not None else candidate.language,
                "学期": candidate.semester or "",
                "状态": "已存在" if already_exists else "新课程",
            }
        )
    return rows


def _refresh_course_import_rows(
    rows: Sequence[dict[str, object]], existing_courses: Sequence[Course]
) -> list[dict[str, object]]:
    """保留用户编辑内容，并用最新数据库状态重新标记候选项。"""

    existing_by_key = {
        course_identity_key(course.name, course.semester): course
        for course in existing_courses
    }
    refreshed: list[dict[str, object]] = []
    for row in rows:
        name = normalize_course_name(_cell_text(row.get("课程名称")))
        semester_text = _cell_text(row.get("学期"))
        semester = normalize_semester(semester_text) or semester_text
        existing = existing_by_key.get(course_identity_key(name, semester))
        already_exists = existing is not None
        refreshed.append(
            {
                "导入?": False if already_exists else bool(row.get("导入?")),
                "课程名称": name,
                "教师": _cell_text(row.get("教师")),
                "语言": (
                    existing.language
                    if existing is not None
                    else _cell_text(row.get("语言")) or "zh"
                ),
                "学期": semester,
                "状态": "已存在" if already_exists else "新课程",
            }
        )
    return refreshed


def import_selected_course_rows(
    rows: Sequence[dict[str, object]], course_service: CourseService
) -> CourseImportResult:
    """逐项复查重复并通过 CourseService 导入已勾选课程。"""

    existing_keys = {
        course_identity_key(course.name, course.semester)
        for course in course_service.list_courses()
    }
    created: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []

    for row in rows:
        if not bool(row.get("导入?")):
            continue

        name = normalize_course_name(_cell_text(row.get("课程名称")))
        display_name = name or "（空课程名称）"
        teacher = _cell_text(row.get("教师")) or None
        language = _cell_text(row.get("语言")) or "zh"
        semester_text = _cell_text(row.get("学期"))
        semester = normalize_semester(semester_text)
        if semester_text and semester is None:
            failed.append((display_name, "学期格式无法识别，请使用如 2026-Fall。"))
            continue

        key = course_identity_key(name, semester)
        if key in existing_keys:
            skipped.append(display_name)
            continue

        try:
            course_service.create_course(
                name=name,
                teacher=teacher,
                language=language,
                semester=semester,
            )
        except StudyOSError as error:
            failed.append((display_name, str(error)))
        except Exception:
            LOGGER.exception("导入课程失败：%s", display_name)
            failed.append((display_name, "导入失败，请查看启动终端中的日志。"))
        else:
            created.append(display_name)
            existing_keys.add(key)

    return CourseImportResult(tuple(created), tuple(skipped), tuple(failed))


def _set_success(message: str) -> None:
    """保存一次性成功消息，供刷新后显示。"""

    st.session_state["studyos_success"] = message


def _show_success() -> None:
    """显示并清除一次性成功消息。"""

    message = st.session_state.pop("studyos_success", None)
    if message:
        st.success(message)


def _run_action(action: Callable[[], object], success_message: str, *,
                event_kind: str | None = None, session_factory=None) -> None:
    """执行 Service 写操作，将异常转换为友好界面提示。"""

    try:
        created = action()
        if event_kind is not None and session_factory is not None:
            record_classroom_creation(created, event_kind, session_factory)
    except StudyOSError as error:
        st.error(friendly_error(error))
    except Exception:
        LOGGER.exception("StudyOS UI 操作失败")
        st.error("操作失败，请查看启动终端中的日志。")
    else:
        _set_success(success_message)
        st.rerun()


def render_home(
    course_service: CourseService,
    knowledge_point_service: KnowledgePointService,
    problem_service: ProblemService,
    mistake_service: MistakeService,
) -> None:
    """只显示当前课程和最近录入的题目。"""

    render_page_header("首页", "从当前课程和已有学习内容继续。")
    courses = course_service.list_courses()
    problems = problem_service.list_problems()
    current = next((course for course in courses if course.id == st.session_state.get("selected_course_id")), None)
    st.subheader("当前课程")
    if not courses:
        render_empty_state("还没有课程", "可在更多中创建课程或导入课表。")
    elif current:
        st.markdown(f"### {current.name}")
        point_count = len(knowledge_point_service.list_knowledge_points(course_id=current.id))
        problem_count = sum(problem.course_id == current.id for problem in problems)
        st.caption(f"{current.semester or '未设置学期'} · {point_count} 个知识点 · {problem_count} 道题")
        st.button("进入课程 →", on_click=open_course, args=(current.id,))
    else:
        st.caption("尚未选择课程。可从侧栏进入一门课程。")
    st.subheader("最近录入")
    if not problems:
        st.caption("暂无题目。")
    for problem in sorted(problems, key=lambda item: item.created_at, reverse=True)[:5]:
        st.button(problem_preview(problem.question, 80) or "图片题目", key=f"home_problem_{problem.id}",
                  on_click=_open_home_problem, args=(problem.id,))
        st.caption(problem.course.name)
        st.divider()


def _open_home_problem(problem_id: int) -> None:
    """从首页打开全局题库中的题目。"""

    navigate("题库")
    st.session_state["problem_detail_selection_all"] = problem_id


def _render_course_create(course_service: CourseService) -> None:
    """渲染新增课程表单。"""

    with st.form("course_create_form", clear_on_submit=False):
        name = st.text_input("课程名称 *")
        code = st.text_input("课程代码")
        teacher = st.text_input("教师")
        language = st.selectbox("语言", LANGUAGE_OPTIONS,
                                format_func=lambda value: LANGUAGE_LABELS[value])
        semester = st.text_input("学期")
        description = st.text_area("描述")
        submitted = st.form_submit_button("创建课程", type="primary")

    if submitted:
        _run_action(
            lambda: course_service.create_course(
                name=name,
                code=code,
                teacher=teacher,
                language=language,
                semester=semester,
                description=description,
            ),
            "课程已创建。",
        )


def _render_course_edit(course_service: CourseService, courses: list[Course]) -> None:
    """渲染课程修改表单。"""

    if not courses:
        st.caption("暂无可修改的课程。")
        return

    courses_by_id = {course.id: course for course in courses}
    labels = _management_course_labels(courses)
    selected_id = st.selectbox(
        "选择课程",
        list(courses_by_id),
        format_func=lambda course_id: labels[course_id],
        key="course_edit_selection",
    )
    selected = courses_by_id[selected_id]
    language = selected.language if selected.language in ALLOWED_LANGUAGES else "zh"

    with st.form(f"course_edit_form_{selected.id}"):
        name = st.text_input("课程名称 *", value=selected.name)
        code = st.text_input("课程代码", value=selected.code or "")
        teacher = st.text_input("教师", value=selected.teacher or "")
        updated_language = st.selectbox(
            "语言", LANGUAGE_OPTIONS, index=LANGUAGE_OPTIONS.index(language),
            format_func=lambda value: LANGUAGE_LABELS[value],
        )
        semester = st.text_input("学期", value=selected.semester or "")
        description = st.text_area("描述", value=selected.description or "")
        submitted = st.form_submit_button("保存修改", type="primary")

    if submitted:
        _run_action(
            lambda: course_service.update_course(
                selected.id,
                name=name,
                code=code,
                teacher=teacher,
                language=updated_language,
                semester=semester,
                description=description,
            ),
            "课程已更新。",
        )


def _render_course_delete(course_service: CourseService, courses: list[Course]) -> None:
    """渲染课程删除区域。"""

    if not courses:
        st.caption("暂无可删除的课程。")
        return

    courses_by_id = {course.id: course for course in courses}
    labels = _management_course_labels(courses)
    selected_id = st.selectbox(
        "选择要删除的课程",
        list(courses_by_id),
        format_func=lambda course_id: labels[course_id],
        key="course_delete_selection",
    )
    selected = courses_by_id[selected_id]
    st.caption("已有知识点、题目或学习记录的课程受到依赖保护。")
    if confirm_delete("课程", selected.name, checkbox_key=f"course_delete_confirm_{selected.id}"):
        _run_action(lambda: course_service.delete_course(selected.id), "课程已删除。")


def render_courses(course_service: CourseService) -> None:
    """渲染课程列表、新增、修改和删除界面。"""

    render_page_header("课程管理", "创建和维护课程，或从课表导入。")
    courses = course_service.list_courses()
    if courses:
        st.dataframe(course_table_rows(courses), hide_index=True, width="stretch")
    else:
        render_empty_state("还没有课程", "可在下方创建课程，或从“更多 → 课表导入”添加。")

    create_tab, edit_tab, delete_tab = st.tabs(
        ["新增课程", "修改课程", "删除课程"],
        key="course_management_tabs", on_change="rerun",
    )
    with create_tab:
        _render_course_create(course_service)
    with edit_tab:
        _render_course_edit(course_service, courses)
    with delete_tab:
        _render_course_delete(course_service, courses)


def _render_knowledge_create(
    knowledge_point_service: KnowledgePointService,
    course: Course,
) -> None:
    """渲染新增知识点表单。"""

    with st.form(f"knowledge_create_form_{course.id}"):
        name = st.text_input("知识点名称 *")
        chapter = st.text_input("章节")
        description = st.text_area("描述")
        importance = st.select_slider("重要程度", options=[1, 2, 3, 4, 5], value=3)
        mastery = st.slider("掌握度", min_value=0, max_value=100, value=0)
        submitted = st.form_submit_button("创建知识点", type="primary")

    if submitted:
        _run_action(
            lambda: knowledge_point_service.create_knowledge_point(
                course_id=course.id,
                name=name,
                chapter=chapter,
                description=description,
                importance=importance,
                mastery=mastery,
            ),
            "知识点已创建。",
            event_kind="knowledge_point",
            session_factory=knowledge_point_service._session_factory,
        )


def _render_knowledge_edit(
    knowledge_point_service: KnowledgePointService,
    knowledge_points: list[KnowledgePoint],
) -> None:
    """渲染知识点修改表单。"""

    if not knowledge_points:
        st.caption("当前课程暂无可修改的知识点。")
        return

    points_by_id = {point.id: point for point in knowledge_points}
    selected_id = st.selectbox(
        "选择知识点",
        list(points_by_id),
        format_func=lambda point_id: knowledge_point_label(points_by_id[point_id]),
        key="knowledge_edit_selection",
    )
    selected = points_by_id[selected_id]

    with st.form(f"knowledge_edit_form_{selected.id}"):
        name = st.text_input("知识点名称 *", value=selected.name)
        chapter = st.text_input("章节", value=selected.chapter or "")
        description = st.text_area("描述", value=selected.description or "")
        importance = st.select_slider(
            "重要程度", options=[1, 2, 3, 4, 5], value=selected.importance
        )
        mastery = st.slider(
            "掌握度", min_value=0, max_value=100, value=selected.mastery
        )
        st.progress(selected.mastery, text=f"当前掌握度：{selected.mastery}")
        submitted = st.form_submit_button("保存修改", type="primary")

    if submitted:
        _run_action(
            lambda: knowledge_point_service.update_knowledge_point(
                selected.id,
                name=name,
                chapter=chapter,
                description=description,
                importance=importance,
                mastery=mastery,
            ),
            "知识点已更新。",
        )


def _render_knowledge_delete(
    knowledge_point_service: KnowledgePointService,
    knowledge_points: list[KnowledgePoint],
) -> None:
    """渲染知识点删除区域。"""

    if not knowledge_points:
        st.caption("当前课程暂无可删除的知识点。")
        return

    points_by_id = {point.id: point for point in knowledge_points}
    selected_id = st.selectbox(
        "选择要删除的知识点",
        list(points_by_id),
        format_func=lambda point_id: knowledge_point_label(points_by_id[point_id]),
        key="knowledge_delete_selection",
    )
    selected = points_by_id[selected_id]
    st.caption("已被题目引用的知识点受到依赖保护。")
    if confirm_delete("知识点", selected.name, checkbox_key=f"knowledge_delete_confirm_{selected.id}"):
        _run_action(lambda: knowledge_point_service.delete_knowledge_point(selected.id), "知识点已删除。")


def render_knowledge_points(
    course_service: CourseService,
    knowledge_point_service: KnowledgePointService,
) -> None:
    """渲染默认跨课程的知识点浏览界面。"""

    render_page_header("知识点", "浏览和回顾所有课程的知识点。")
    courses = course_service.list_courses()
    if not courses:
        render_empty_state("还没有课程", "请打开“更多 → 课程管理”创建课程。")
        return
    courses_by_id = {course.id: course for course in courses}
    points = knowledge_point_service.list_knowledge_points()
    selected = _render_knowledge_browse(points, "all", courses_by_id)
    if selected is not None:
        with st.expander("更多操作"):
            edit_tab, delete_tab = st.tabs(["编辑知识点", "删除知识点"])
            with edit_tab:
                _render_knowledge_edit(knowledge_point_service, [selected])
            with delete_tab:
                _render_knowledge_delete(knowledge_point_service, [selected])
    else:
        with st.expander("＋ 添加知识点"):
            selected_course_id = st.selectbox(
                "所属课程", list(courses_by_id),
                format_func=lambda course_id: courses_by_id[course_id].name,
                key="knowledge_create_course",
            )
            _render_knowledge_create(knowledge_point_service, courses_by_id[selected_course_id])


def _open_knowledge_detail(scope: int | str, point_id: int) -> None:
    """打开知识点详情。"""

    st.session_state[f"knowledge_detail_selection_{scope}"] = point_id


def _render_knowledge_browse(
    points: list[KnowledgePoint], scope: int | str, courses_by_id: dict[int, Course] | None = None,
) -> KnowledgePoint | None:
    """按课程或全局范围显示知识点列表与单项详情。"""

    selected_key = f"knowledge_detail_selection_{scope}"
    selected = next((point for point in points if point.id == st.session_state.get(selected_key)), None)
    if selected is not None:
        st.button("← 返回知识点列表", on_click=st.session_state.pop, args=(selected_key,))
        st.subheader(selected.name)
        st.write(selected.description or "暂无描述。")
        st.caption(f"{selected.course.name} · {selected.chapter or '未分章节'} · 重要程度 {selected.importance}/5")
        st.progress(selected.mastery, text=f"掌握度 {selected.mastery}%")
        return selected
    st.session_state.pop(selected_key, None)

    search = (st.text_input("搜索知识点", placeholder="搜索名称、章节或描述",
                            key=f"knowledge_search_{scope}",
                            persist_state="session") or "").strip().casefold()
    filter_course_id = None
    if courses_by_id is not None:
        if st.session_state.get("knowledge_filter_course_all") not in [None, *courses_by_id]:
            st.session_state["knowledge_filter_course_all"] = None
        with st.popover("筛选课程"):
            filter_course_id = st.selectbox(
                "课程", [None, *courses_by_id],
                format_func=lambda value: "全部课程" if value is None else courses_by_id[value].name,
                key="knowledge_filter_course_all", persist_state="session",
            )
    filtered = [
        point for point in points
        if (filter_course_id is None or point.course_id == filter_course_id)
        and (not search or any(
            search in (value or "").casefold()
            for value in (point.name, point.chapter, point.description, point.course.name)
        ))
    ]
    if not filtered:
        render_empty_state("暂无匹配知识点", "可调整搜索和筛选，或添加知识点。")
        return None
    st.caption(f"找到 {len(filtered)} 个知识点")
    for point in filtered:
        st.button(point.name, key=f"knowledge_open_{scope}_{point.id}",
                  on_click=_open_knowledge_detail, args=(scope, point.id))
        st.caption(f"{point.course.name} · {point.chapter or '未分章节'} · 掌握度 {point.mastery}%")
        st.divider()
    return None


def render_course_knowledge(
    knowledge_point_service: KnowledgePointService,
    course: Course,
    knowledge_points: list[KnowledgePoint],
) -> None:
    """课程工作区内的知识点浏览与管理入口。"""

    selected = _render_knowledge_browse(knowledge_points, course.id)
    if selected is not None:
        with st.expander("更多操作"):
            edit_tab, delete_tab = st.tabs(["编辑知识点", "删除知识点"])
            with edit_tab:
                _render_knowledge_edit(knowledge_point_service, [selected])
            with delete_tab:
                _render_knowledge_delete(knowledge_point_service, [selected])
    else:
        with st.expander("＋ 添加知识点"):
            _render_knowledge_create(knowledge_point_service, course)


def _knowledge_point_option_label(
    knowledge_point_id: int | None,
    knowledge_points_by_id: dict[int, KnowledgePoint],
) -> str:
    """返回题目表单中的可选知识点标签。"""

    if knowledge_point_id is None:
        return "不关联知识点"
    return knowledge_point_label(knowledge_points_by_id[knowledge_point_id])


def _open_mistake_create(problem_id: int) -> None:
    """记录题库快捷入口目标，并在下一次 rerun 切换到错题页。"""

    st.session_state["mistake_prefill_problem_id"] = problem_id
    navigate("错题")


def _render_problem_details(
    problem: Problem, mistake_service: MistakeService, problem_service: ProblemService
) -> None:
    """显示一道题的完整信息，并默认折叠答案。"""

    st.subheader("题目详情")
    if problem.attachments and problem.question.startswith("图片题目 · "):
        st.caption(problem.question)
    else:
        st.markdown("**题目**")
        st.text(problem.question)
    render_problem_images(problem, problem_service.storage)
    with st.expander("查看答案", key=f"problem_answer_{problem.id}"):
        st.text(problem.answer or "暂无答案。")
    point_name = problem.knowledge_point.name if problem.knowledge_point else "未关联知识点"
    st.caption(f"{problem.course.name} · {point_name} · {problem.chapter or '未分章节'} · {DIFFICULTY_LABELS[problem.difficulty]}")
    with st.expander("详细信息"):
        st.table(
            {
                "来源": problem.source or "-",
                "创建时间": problem.created_at.isoformat(sep=" ", timespec="seconds"),
                "更新时间": problem.updated_at.isoformat(sep=" ", timespec="seconds"),
            },
            border="horizontal",
            width="content",
        )
    attachment_service = ProblemAttachmentService(
        problem_service._session_factory, problem_service.storage
    )
    with st.expander("附件 / 图片"):
        upload_version_key = f"problem_upload_version_{problem.id}"
        upload_version = st.session_state.get(upload_version_key, 0)
        files = st.file_uploader(
            "添加图片", type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True,
            key=f"problem_images_{problem.id}_{upload_version}",
        )
        if st.button("保存新图片", key=f"problem_upload_{problem.id}", disabled=not files):
            def add_files() -> None:
                attachment_service.add_images(
                    problem.id,
                    [ImageUpload(file.name, file.type, file.getvalue()) for file in files],
                )
                st.session_state[upload_version_key] = upload_version + 1

            _run_action(
                add_files,
                "图片已添加。",
            )
        for attachment in problem.attachments:
            with st.container(border=True):
                confirmed = confirm_delete(
                    "图片", attachment.original_filename,
                    checkbox_key=f"problem_attachment_confirm_{attachment.id}",
                    button_key=f"problem_attachment_delete_{attachment.id}",
                )
            if confirmed:
                _run_action(
                    lambda attachment_id=attachment.id: attachment_service.delete_attachment(attachment_id),
                    "图片已删除。",
                )
    mistake_count = len(mistake_service.list_mistakes(problem_id=problem.id))
    st.caption(f"错题记录：{mistake_count} 条")
    st.button(
        "加入错题本",
        type="primary",
        width="stretch",
        key=f"problem_add_to_mistakes_{problem.id}",
        icon=":material/library_add:",
        on_click=_open_mistake_create,
        args=(problem.id,),
    )
    render_problem_ai(problem.id, problem_service)


def _open_problem_detail(scope: int | str, problem_id: int) -> None:
    """在当前题库范围打开题目详情。"""

    st.session_state[f"problem_detail_selection_{scope}"] = problem_id


def _close_problem_detail(scope: int | str) -> None:
    """返回题目列表，保留已有搜索和筛选条件。"""

    st.session_state.pop(f"problem_detail_selection_{scope}", None)


def _render_problem_browse(
    problem_service: ProblemService,
    mistake_service: MistakeService,
    course: Course | None,
    knowledge_points: list[KnowledgePoint],
    all_course_problems: list[Problem],
    courses: list[Course] | None = None,
) -> int | None:
    """渲染题目搜索、筛选、列表和详情。"""

    scope = course.id if course else "all"
    selected_key = f"problem_detail_selection_{scope}"
    selected = next((problem for problem in all_course_problems if problem.id == st.session_state.get(selected_key)), None)
    if selected is not None:
        st.button("← 返回题目列表", on_click=_close_problem_detail, args=(scope,))
        _render_problem_details(selected, mistake_service, problem_service)
        return selected.id
    st.session_state.pop(selected_key, None)

    filter_course_id = course.id if course else st.session_state.get("problem_filter_course_all")
    if course is None:
        valid_course_ids = {item.id for item in (courses or [])}
        if filter_course_id not in valid_course_ids:
            filter_course_id = None
            st.session_state["problem_filter_course_all"] = None
    visible_points = [
        point for point in knowledge_points
        if filter_course_id is None or point.course_id == filter_course_id
    ]
    points_by_id = {point.id: point for point in visible_points}
    knowledge_filter_options: list[tuple[str, int | None]] = [
        ("all", None),
        ("unassigned", None),
        *(("point", point.id) for point in visible_points),
    ]
    knowledge_filter_key = f"problem_knowledge_filter_{scope}"
    if st.session_state.get(knowledge_filter_key) not in knowledge_filter_options:
        st.session_state[knowledge_filter_key] = ("all", None)

    def knowledge_filter_label(option: tuple[str, int | None]) -> str:
        kind, point_id = option
        if kind == "all":
            return "全部知识点"
        if kind == "unassigned":
            return "未关联知识点"
        point = points_by_id[point_id]  # type: ignore[index]
        return point.name if course is not None else f"{course_label(point.course)} / {point.name}"

    chapters = sorted({
        problem.chapter for problem in all_course_problems
        if problem.chapter and (filter_course_id is None or problem.course_id == filter_course_id)
    })
    chapter_filter_key = f"problem_chapter_filter_{scope}"
    if st.session_state.get(chapter_filter_key) not in [None, *chapters]:
        st.session_state[chapter_filter_key] = None
    search = st.text_input(
        "搜索题目", type="search", live="500ms", key=f"problem_search_{scope}",
        placeholder="搜索题目或答案",
        persist_state="session",
    )
    with st.popover("筛选"):
        if course is None:
            courses_by_id = {item.id: item for item in (courses or [])}
            filter_course_id = st.selectbox(
                "课程", [None, *courses_by_id],
                format_func=lambda value: "全部课程" if value is None else courses_by_id[value].name,
                key="problem_filter_course_all", persist_state="session",
            )
        knowledge_filter = st.selectbox(
            "知识点筛选",
            knowledge_filter_options,
            format_func=knowledge_filter_label,
            key=knowledge_filter_key,
            persist_state="session",
        )
        difficulty = st.selectbox(
            "难度筛选",
            [None, *DIFFICULTY_LABELS],
            format_func=lambda value: (
                "全部难度" if value is None else DIFFICULTY_LABELS[value]
            ),
            key=f"problem_difficulty_filter_{scope}",
            persist_state="session",
        )
        chapter = st.selectbox(
            "章节筛选",
            [None, *chapters],
            format_func=lambda value: "全部章节" if value is None else value,
            key=chapter_filter_key,
            persist_state="session",
        )

    filter_kind, filtered_point_id = knowledge_filter
    problems = problem_service.list_problems(
        course_id=filter_course_id,
        knowledge_point_id=(
            filtered_point_id if filter_kind == "point" else None
        ),
        unassigned_only=filter_kind == "unassigned",
        chapter=chapter,
        difficulty=difficulty,
        search=search,
    )
    if not problems:
        render_empty_state("暂无题目", "可调整筛选，或使用“＋ 添加内容”添加题目。")
        return None

    st.caption(f"找到 {len(problems)} 道题目")
    for problem in problems:
        st.button(problem_preview(problem.question, 90) or "图片题目",
                  key=f"problem_open_{scope}_{problem.id}",
                  on_click=_open_problem_detail, args=(scope, problem.id))
        point_name = problem.knowledge_point.name if problem.knowledge_point else "未关联知识点"
        image_count = len(problem.attachments)
        image_label = f" · 图片 {image_count} 张" if image_count else ""
        st.caption(f"{problem.course.name} · {point_name} · {problem.chapter or '未分章节'} · {DIFFICULTY_LABELS[problem.difficulty]}{image_label}")
        st.divider()
    return None


def _render_problem_create(
    problem_service: ProblemService,
    course: Course,
    knowledge_points: list[KnowledgePoint],
) -> None:
    """渲染新增题目表单。"""

    points_by_id = {point.id: point for point in knowledge_points}
    if not knowledge_points:
        st.caption(
            "该课程暂时没有知识点，你仍可以先保存题目。以后可以再补充知识点关联。"
        )

    with st.form(f"problem_create_form_{course.id}"):
        st.caption(f"所属课程：{course.name}")
        knowledge_point_id = st.selectbox(
            "知识点（可选）",
            [None, *points_by_id],
            format_func=lambda point_id: _knowledge_point_option_label(
                point_id, points_by_id
            ),
            key=f"problem_create_knowledge_{course.id}",
        )
        chapter = st.text_input("章节", key=f"problem_create_chapter_{course.id}")
        question = st.text_area(
            "题目 *", height=180, key=f"problem_create_question_{course.id}"
        )
        answer = st.text_area(
            "答案", height=180, key=f"problem_create_answer_{course.id}"
        )
        difficulty = st.selectbox(
            "难度",
            list(DIFFICULTY_LABELS),
            index=2,
            format_func=lambda value: DIFFICULTY_LABELS[value],
            key=f"problem_create_difficulty_{course.id}",
        )
        source = st.text_input("来源", key=f"problem_create_source_{course.id}")
        submitted = st.form_submit_button("添加题目", type="primary")

    if submitted:
        _run_action(
            lambda: problem_service.create_problem(
                course_id=course.id,
                knowledge_point_id=knowledge_point_id,
                chapter=chapter,
                question=question,
                answer=answer,
                difficulty=difficulty,
                source=source,
            ),
            "题目已保存。",
            event_kind="problem",
            session_factory=problem_service._session_factory,
        )


def _render_problem_edit(
    problem_service: ProblemService,
    course: Course,
    knowledge_points: list[KnowledgePoint],
    problems: list[Problem],
) -> None:
    """渲染题目修改表单，包括清除知识点关联。"""

    if not problems:
        st.caption("当前课程暂无可修改的题目。")
        return

    problems_by_id = {problem.id: problem for problem in problems}
    selected_problem_id = st.selectbox(
        "选择要修改的题目",
        list(problems_by_id),
        format_func=lambda problem_id: problem_label(problems_by_id[problem_id]),
        key=f"problem_edit_selection_{course.id}",
    )
    selected = problems_by_id[selected_problem_id]
    points_by_id = {point.id: point for point in knowledge_points}
    point_options = [None, *points_by_id]
    current_point_id = (
        selected.knowledge_point_id
        if selected.knowledge_point_id in points_by_id
        else None
    )

    with st.form(f"problem_edit_form_{selected.id}"):
        st.caption(f"所属课程：{course.name}（本阶段不可修改）")
        knowledge_point_id = st.selectbox(
            "知识点（可选）",
            point_options,
            index=point_options.index(current_point_id),
            format_func=lambda point_id: _knowledge_point_option_label(
                point_id, points_by_id
            ),
            key=f"problem_edit_knowledge_{selected.id}",
        )
        chapter = st.text_input(
            "章节",
            value=selected.chapter or "",
            key=f"problem_edit_chapter_{selected.id}",
        )
        question = st.text_area(
            "题目 *",
            value=selected.question,
            height=180,
            key=f"problem_edit_question_{selected.id}",
        )
        answer = st.text_area(
            "答案",
            value=selected.answer or "",
            height=180,
            key=f"problem_edit_answer_{selected.id}",
        )
        difficulty = st.selectbox(
            "难度",
            list(DIFFICULTY_LABELS),
            index=list(DIFFICULTY_LABELS).index(selected.difficulty),
            format_func=lambda value: DIFFICULTY_LABELS[value],
            key=f"problem_edit_difficulty_{selected.id}",
        )
        source = st.text_input(
            "来源",
            value=selected.source or "",
            key=f"problem_edit_source_{selected.id}",
        )
        submitted = st.form_submit_button("保存修改", type="primary")

    if submitted:
        _run_action(
            lambda: problem_service.update_problem(
                selected.id,
                knowledge_point_id=knowledge_point_id,
                chapter=chapter,
                question=question,
                answer=answer,
                difficulty=difficulty,
                source=source,
            ),
            "题目已更新。",
        )


def _render_problem_delete(
    problem_service: ProblemService,
    course: Course,
    problems: list[Problem],
) -> None:
    """渲染题目删除与确认区域。"""

    if not problems:
        st.caption("当前课程暂无可删除的题目。")
        return

    problems_by_id = {problem.id: problem for problem in problems}
    selected_problem_id = st.selectbox(
        "选择要删除的题目",
        list(problems_by_id),
        format_func=lambda problem_id: problem_label(problems_by_id[problem_id]),
        key=f"problem_delete_selection_{course.id}",
    )
    selected = problems_by_id[selected_problem_id]
    if confirm_delete("题目", problem_preview(selected.question, 50),
                      checkbox_key=f"problem_delete_confirm_{selected.id}",
                      button_key=f"problem_delete_{selected.id}"):
        _run_action(lambda: problem_service.delete_problem(selected.id), "题目已删除。")


def render_problems(
    course_service: CourseService,
    knowledge_point_service: KnowledgePointService,
    problem_service: ProblemService,
    mistake_service: MistakeService,
) -> None:
    """渲染按课程管理的题库页面。"""

    render_page_header("题库", "搜索、浏览和回顾所有课程的题目。")
    courses = course_service.list_courses()
    if not courses:
        render_empty_state("还没有课程", "请创建课程或导入课表后再录题。")
        return

    render_course_problems(knowledge_point_service, problem_service, mistake_service, None, courses)


def render_course_problems(
    knowledge_point_service: KnowledgePointService,
    problem_service: ProblemService,
    mistake_service: MistakeService,
    course: Course | None,
    courses: list[Course] | None = None,
) -> None:
    """共享题库核心；课程工作区传入课程，全局跨课程视图传入空值。"""

    knowledge_points = knowledge_point_service.list_knowledge_points(
        course_id=course.id if course else None
    )
    problems = problem_service.list_problems(course_id=course.id if course else None)

    st.button("＋ 添加内容", type="primary", on_click=navigate, args=("添加内容",))
    selected_id = _render_problem_browse(
        problem_service, mistake_service, course, knowledge_points, problems, courses
    )
    selected = [problem for problem in problems if problem.id == selected_id]
    with st.expander("更多操作"):
        if selected:
            selected_course = selected[0].course
            selected_points = knowledge_point_service.list_knowledge_points(course_id=selected_course.id)
            edit_tab, delete_tab, create_area = st.tabs(["编辑题目", "删除题目", "完整录入表单"])
            with edit_tab:
                _render_problem_edit(problem_service, selected_course, selected_points, selected)
            with delete_tab:
                _render_problem_delete(problem_service, selected_course, selected)
        else:
            st.markdown("**完整录入表单**")
            create_area = st.container()
        with create_area:
            if course is None:
                courses_by_id = {item.id: item for item in (courses or [])}
                if not courses_by_id:
                    st.caption("请从“＋ 添加内容”选择课程后录入。")
                else:
                    create_course_id = st.selectbox(
                        "录入到课程", list(courses_by_id), index=None,
                        placeholder="请选择课程",
                        format_func=lambda value: courses_by_id[value].name,
                        key="problem_create_course",
                    )
                    if create_course_id is not None:
                        create_points = [point for point in knowledge_points if point.course_id == create_course_id]
                        _render_problem_create(problem_service, courses_by_id[create_course_id], create_points)
            else:
                _render_problem_create(problem_service, course, knowledge_points)


def _show_course_import_result(result: CourseImportResult) -> None:
    """显示逐项导入后的成功、跳过和失败摘要。"""

    if result.created:
        st.success(
            f"成功导入 {len(result.created)} 门课程：{'、'.join(result.created)}"
        )
    if result.skipped:
        st.warning(
            f"跳过 {len(result.skipped)} 门已存在课程：{'、'.join(result.skipped)}"
        )
    if result.failed:
        details = "；".join(f"{name}：{reason}" for name, reason in result.failed)
        st.error(f"{len(result.failed)} 门课程导入失败：{details}")
    if not result.created and not result.skipped and not result.failed:
        st.info("没有勾选需要导入的课程。")


def render_timetable_import(course_service: CourseService) -> None:
    """渲染 Word 课表解析、编辑预览和确认导入页面。"""

    render_page_header("课表导入", "解析 Word 课表，预览并确认需要添加的课程。")
    st.caption("解析只生成预览；确认导入后才会保存课程。")

    previous_result = st.session_state.pop("timetable_import_result", None)
    if isinstance(previous_result, CourseImportResult):
        _show_course_import_result(previous_result)

    uploaded_file = st.file_uploader(
        "选择表格式 Word 课表",
        type=["docx"],
        key="timetable_docx_file",
    )
    if st.button("解析课表", type="secondary"):
        if uploaded_file is None:
            st.error("请先选择一个 .docx 课表文件。")
        else:
            try:
                candidates = parse_timetable_docx(uploaded_file.getvalue())
            except TimetableParseError as error:
                st.session_state.pop("timetable_import_rows", None)
                st.error(str(error))
            except Exception:
                st.session_state.pop("timetable_import_rows", None)
                LOGGER.exception("解析 Word 课表失败")
                st.error("课表解析失败，请查看启动终端中的日志。")
            else:
                st.session_state["timetable_import_rows"] = build_course_import_rows(
                    candidates, course_service.list_courses()
                )
                st.session_state["timetable_editor_version"] = (
                    st.session_state.get("timetable_editor_version", 0) + 1
                )
                st.success(f"已解析 {len(candidates)} 门不重复课程，请确认下方预览。")

    preview_rows = st.session_state.get("timetable_import_rows")
    if not isinstance(preview_rows, list) or not preview_rows:
        render_empty_state("尚无解析结果", "上传课表后点击“解析课表”即可预览。")
        return

    st.subheader("导入预览")
    st.caption("已存在课程默认不勾选；课程名称、教师、语言和学期均可在表格中修改。")
    preview_frame = pd.DataFrame(
        preview_rows,
        columns=["导入?", "课程名称", "教师", "语言", "学期", "状态"],
    )
    preview_frame["语言"] = preview_frame["语言"].map(
        lambda value: LANGUAGE_LABELS.get(value, value)
    )
    editor_version = st.session_state.get("timetable_editor_version", 0)
    edited_frame = st.data_editor(
        preview_frame,
        column_config={
            "导入?": st.column_config.CheckboxColumn(
                "导入?", help="勾选后才会在确认时尝试导入。", width="small"
            ),
            "课程名称": st.column_config.TextColumn(
                "课程名称", required=True, width="large"
            ),
            "教师": st.column_config.TextColumn("教师", width="medium"),
            "语言": st.column_config.SelectboxColumn(
                "语言", options=list(LANGUAGE_LABELS.values()), required=True, width="small"
            ),
            "学期": st.column_config.TextColumn(
                "学期", help="规范格式示例：2026-Fall", width="medium"
            ),
            "状态": st.column_config.TextColumn("状态", disabled=True, width="small"),
        },
        disabled=["状态"],
        hide_index=True,
        num_rows="fixed",
        width="stretch",
        key=f"timetable_course_editor_{editor_version}",
    )

    if st.button("导入选中的课程", type="primary"):
        edited_rows = edited_frame.to_dict(orient="records")
        language_codes = {label: code for code, label in LANGUAGE_LABELS.items()}
        for row in edited_rows:
            row["语言"] = language_codes.get(row["语言"], row["语言"])
        result = import_selected_course_rows(edited_rows, course_service)
        st.session_state["timetable_import_rows"] = _refresh_course_import_rows(
            edited_rows, course_service.list_courses()
        )
        st.session_state["timetable_editor_version"] = editor_version + 1
        st.session_state["timetable_import_result"] = result
        st.rerun()


def _legacy_main(
    course_service: CourseService | None = None,
    knowledge_point_service: KnowledgePointService | None = None,
    problem_service: ProblemService | None = None,
    mistake_service: MistakeService | None = None,
) -> None:
    """启动 StudyOS Streamlit 界面。"""

    st.set_page_config(page_title="StudyOS", page_icon="📚", layout="wide")
    st.html("""<style>
        [data-testid="stMainBlockContainer"] { max-width: 1000px; }
        [data-testid="stSidebar"] [class*="st-key-nav_course_"] button {
            min-height: 1.9rem;
            padding-block: 0.15rem;
            justify-content: flex-start;
        }
        [data-testid="stSidebar"] [class*="st-key-nav_courses"] [data-testid="stVerticalBlock"] {
            gap: 0.25rem;
        }
        @media (max-width: 768px) {
            [data-testid="stMainBlockContainer"] {
                max-width: 100%;
                padding-left: 1rem;
                padding-right: 1rem;
            }
        }
    </style>""")
    if not render_login_gate():
        return
    course_service = course_service or CourseService()
    knowledge_point_service = knowledge_point_service or KnowledgePointService()
    problem_service = problem_service or ProblemService()
    mistake_service = mistake_service or MistakeService()

    try:
        courses = course_service.list_courses()
        page = render_navigation(courses)
        if page != st.session_state.get("last_page") and page == "添加内容":
            recent = st.session_state.get("selected_course_id")
            st.session_state["capture_target_course"] = (
                recent if any(course.id == recent for course in courses) else None
            )
        if page != st.session_state.get("last_page") and page == "快速录题":
            st.session_state["quick_course"] = st.session_state.get("selected_course_id")
        if page != st.session_state.get("last_page") and page == "聊天记录导入":
            st.session_state["chat_import_course_id"] = st.session_state.get("selected_course_id")
        st.session_state["last_page"] = page
        _show_success()

        if page == "首页":
            render_home(
                course_service,
                knowledge_point_service,
                problem_service,
                mistake_service,
            )
        elif page == "添加内容":
            render_capture_launcher(courses)
        elif page == "StudyOS AI":
            render_ai_page(course_service, knowledge_point_service,
                           problem_service, mistake_service)
        elif page == "学习记忆":
            render_memory_page(course_service, knowledge_point_service,
                               problem_service, mistake_service,
                               MemoryService(course_service._session_factory))
        elif page == "快速录题":
            render_quick_capture(course_service, knowledge_point_service, problem_service)
        elif page == "聊天记录导入":
            render_chat_import(course_service, knowledge_point_service, problem_service)
        elif page == "课程管理":
            render_courses(course_service)
        elif page == "课程工作区":
            course = next(item for item in courses if item.id == st.session_state["selected_course_id"])
            render_course_workspace(
                course, knowledge_point_service, problem_service, mistake_service,
                render_course_knowledge, render_course_problems,
            )
        elif page == "知识点":
            render_knowledge_points(course_service, knowledge_point_service)
        elif page == "题库":
            render_problems(
                course_service,
                knowledge_point_service,
                problem_service,
                mistake_service,
            )
        elif page == "错题":
            render_mistakes(
                course_service,
                knowledge_point_service,
                problem_service,
                mistake_service,
            )
        else:
            render_timetable_import(course_service)
    except StudyOSError as error:
        st.error(friendly_error(error))
    except Exception:
        LOGGER.exception("StudyOS UI 页面加载失败")
        st.error("页面加载失败，请查看启动终端中的日志。")


def main(
    course_service: CourseService | None = None,
    knowledge_point_service: KnowledgePointService | None = None,
    problem_service: ProblemService | None = None,
    mistake_service: MistakeService | None = None,
) -> None:
    """正式入口只渲染管理和调试界面。"""
    from studyos.ui.admin_console import render_admin_console

    render_admin_console(course_service, knowledge_point_service,
                         problem_service, mistake_service)


if __name__ == "__main__":
    main()
