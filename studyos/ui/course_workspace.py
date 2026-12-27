"""课程工作区：组合现有 Service 和共享 renderer，不引入新实体。"""

from dataclasses import dataclass, field
from collections.abc import Sequence

import streamlit as st

from studyos.database.models import KnowledgePoint, Problem
from studyos.services.course_service import CourseService
from studyos.ui.classroom_page import render_course_classroom
from studyos.ui.components import render_empty_state
from studyos.ui.navigation import open_course_management, navigate
from studyos.ui.ai_page import open_course_ai


@dataclass
class DerivedChapter:
    """由现有 chapter 字段派生的展示分组，不是 Chapter 数据模型。"""
    name: str | None
    knowledge_points: list[KnowledgePoint] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)


def build_course_chapters(
    knowledge_points: Sequence[KnowledgePoint], problems: Sequence[Problem]
) -> list[DerivedChapter]:
    """聚合当前课程两类数据的 chapter；字符串排序，未分章节最后。"""
    groups: dict[str | None, DerivedChapter] = {}
    for attribute, items in (("knowledge_points", knowledge_points), ("problems", problems)):
        for item in items:
            name = item.chapter if item.chapter and item.chapter.strip() else None
            group = groups.setdefault(name, DerivedChapter(name))
            getattr(group, attribute).append(item)
    return [groups[name] for name in sorted(groups, key=lambda name: (name is None, name or ""))]


def _view_problem(problem: Problem) -> None:
    """在当前课程的题目视图打开原题。"""
    course_id = problem.course_id
    st.session_state["selected_course_id"] = course_id
    st.session_state[f"workspace_tabs_{course_id}"] = "题目"
    st.session_state[f"problem_detail_selection_{course_id}"] = problem.id


def _select_chapter(course_id: int, index: int) -> None:
    """从概览跳至已选章节，不创建章节实体。"""
    st.session_state[f"workspace_chapter_index_{course_id}"] = index
    st.session_state[f"workspace_tabs_{course_id}"] = "章节"


def _add_knowledge(course_id: int) -> None:
    """在工作区直接切换到知识点新增区域。"""
    st.session_state[f"workspace_tabs_{course_id}"] = "知识点"


def render_course_workspace(course, point_service, problem_service, mistake_service,
                            render_knowledge, render_problems) -> None:
    """以课程内容为主，管理动作放入次级菜单。"""
    st.session_state["selected_course_id"] = course.id
    st.header(course.name)
    with st.popover("⋯", help="课程管理"):
        st.button("编辑课程", on_click=open_course_management,
                  args=("修改课程", course.id), width="stretch")
        st.button("删除课程", on_click=open_course_management,
                  args=("删除课程", course.id), width="stretch")
    languages = {"zh": "中文", "en": "英语", "ru": "俄语", "mixed": "混合语言"}
    details = [course.teacher, course.semester, languages.get(course.language, course.language)]
    st.caption(" · ".join(value for value in details if value))
    st.button("问 AI", key=f"course_ask_ai_{course.id}",
              on_click=open_course_ai, args=(course.id,))
    render_course_classroom(course, CourseService(point_service._session_factory),
                            point_service, problem_service, mistake_service)
    points = point_service.list_knowledge_points(course_id=course.id)
    problems = problem_service.list_problems(course_id=course.id)
    chapters = build_course_chapters(points, problems)
    st.caption(f"{len(chapters)} 个章节 · {len(points)} 个知识点 · {len(problems)} 道题")
    if not points and not problems:
        render_empty_state("这门课程还没有学习内容", "可以先录入题目或添加知识点。")
        with st.container(horizontal=True):
            st.button("＋ 添加内容", on_click=navigate, args=("添加内容",))
            st.button("添加知识点", on_click=_add_knowledge, args=(course.id,))
    overview_tab, chapter_tab, knowledge_tab, problem_tab = st.tabs(
        ["概览", "章节", "知识点", "题目"], key=f"workspace_tabs_{course.id}", on_change="rerun"
    )
    with overview_tab:
        if chapters:
            st.subheader("章节概览")
            for index, chapter in enumerate(chapters):
                label = chapter.name if chapter.name is not None else "未分章节"
                st.button(label, key=f"overview_chapter_{course.id}_{index}",
                          on_click=_select_chapter, args=(course.id, index))
                st.caption(f"{len(chapter.knowledge_points)} 个知识点 · {len(chapter.problems)} 道题")
                st.divider()
    with chapter_tab:
        if not chapters:
            render_empty_state("暂无章节内容", "添加知识点或题目后会自动汇总。")
        else:
            selection_key = f"workspace_chapter_index_{course.id}"
            if st.session_state.get(selection_key, 0) >= len(chapters):
                st.session_state[selection_key] = 0
            selected_index = st.radio(
                "选择章节", range(len(chapters)),
                format_func=lambda index: chapters[index].name or "未分章节",
                key=selection_key,
            )
            selected = chapters[selected_index]
            st.subheader(selected.name or "未分章节")
            st.caption(f"{len(selected.knowledge_points)} 个知识点 · {len(selected.problems)} 道题")
            st.markdown("**本章知识点**")
            if selected.knowledge_points:
                for point in selected.knowledge_points:
                    st.markdown(point.name)
            else:
                st.caption("暂无知识点。")
            st.markdown("**本章题目**")
            if selected.problems:
                for problem in selected.problems:
                    preview = " ".join(problem.question.split())
                    st.button(preview[:80] + ("…" if len(preview) > 80 else ""),
                              key=f"chapter_problem_{problem.id}",
                              on_click=_view_problem, args=(problem,))
            else:
                st.caption("暂无题目。")
    with knowledge_tab:
        render_knowledge(point_service, course, points)
    with problem_tab:
        render_problems(point_service, problem_service, mistake_service, course)
