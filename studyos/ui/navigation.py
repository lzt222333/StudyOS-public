"""动态课程层级导航与课程上下文。"""

from collections import Counter
import streamlit as st

from studyos.database.models import Course
from studyos.ui.remote_auth import render_logout_button


GLOBAL_PAGES = ("首页", "添加内容", "StudyOS AI", "知识点", "题库", "错题", "快速录题", "聊天记录导入", "课表导入", "学习记忆")


def navigate(page: str) -> None:
    """全局入口与课程入口共享路由，避免遗留课程视图遮盖导航。"""
    st.session_state["course_route"] = None
    st.session_state["main_navigation"] = page


def open_course(course_id: int) -> None:
    """使用课程 ID 保存上下文，不依赖课程名称。"""
    st.session_state["selected_course_id"] = course_id
    st.session_state["course_route"] = "课程工作区"
    st.session_state["main_navigation"] = None


def open_course_management(tab: str | None = None, course_id: int | None = None) -> None:
    """从更多或课程菜单进入低频课程管理。"""
    if tab is not None:
        st.session_state["course_management_tabs"] = tab
    if course_id is not None:
        st.session_state["selected_course_id"] = course_id
        st.session_state["course_edit_selection"] = course_id
        st.session_state["course_delete_selection"] = course_id
    st.session_state["course_route"] = "课程管理"
    st.session_state["main_navigation"] = None


def course_navigation_labels(courses: list[Course]) -> dict[int, str]:
    """重名时使用学期区分，同名同学期时追加 ID。"""
    names = Counter(course.name for course in courses)
    labels = {
        course.id: (
            f"{course.name} · {course.semester or '未设置学期'}"
            if names[course.name] > 1 else course.name
        )
        for course in courses
    }
    duplicates = Counter(labels.values())
    return {key: f"{label} (ID: {key})" if duplicates[label] > 1 else label
            for key, label in labels.items()}


def render_navigation(courses: list[Course]) -> str:
    """每次 rerun 使用 Service 最新结果构建课程子项，并校验失效上下文。"""
    labels = course_navigation_labels(courses)
    selected = st.session_state.get("selected_course_id")
    if selected not in labels and (selected is not None or st.session_state.get("course_route") == "课程工作区"):
        st.session_state.pop("selected_course_id", None)
        st.session_state.pop("quick_course", None)
        if st.session_state.get("course_route") == "课程工作区":
            open_course_management()
            st.session_state["studyos_success"] = "课程已不存在，已返回课程管理。"
    st.session_state.setdefault("main_navigation", "首页")
    if st.session_state.get("main_navigation") not in (*GLOBAL_PAGES, None):
        open_course_management()
    with st.sidebar:
        st.title("StudyOS")
        st.button("＋ 添加内容", key="nav_add_content", type="primary",
                  on_click=navigate, args=("添加内容",), width="stretch")
        st.button("首页", key="nav_home", on_click=navigate, args=("首页",),
                  width="stretch")
        st.button("StudyOS AI", key="nav_ai", on_click=navigate,
                  args=("StudyOS AI",), width="stretch")
        with st.container(key="nav_courses"):
            with st.expander("课程", expanded=False):
                if not courses:
                    st.caption("暂无课程，可在更多中创建或导入。")
                for course in courses:
                    st.button(labels[course.id], key=f"nav_course_{course.id}",
                              on_click=open_course, args=(course.id,), width="stretch", wrap=True,
                              type="tertiary",
                              icon=":material/chevron_right:" if selected == course.id else None)
        st.button("题库", key="nav_problems", on_click=navigate, args=("题库",), width="stretch")
        st.button("错题", key="nav_mistakes", on_click=navigate, args=("错题",), width="stretch")
        st.divider()
        with st.expander("更多", expanded=False):
            st.button("知识点", key="nav_knowledge", on_click=navigate,
                      args=("知识点",), width="stretch")
            st.button("AI 聊天导入", key="nav_chat_import", on_click=navigate,
                      args=("聊天记录导入",), width="stretch")
            st.button("课表导入", key="nav_timetable_import", on_click=navigate,
                      args=("课表导入",), width="stretch")
            st.button("学习记忆", key="nav_memory", on_click=navigate,
                      args=("学习记忆",), width="stretch")
            st.button("课程管理", key="nav_course_management", on_click=open_course_management,
                      width="stretch", wrap=True)
            render_logout_button()
    return st.session_state.get("course_route") or st.session_state.get("main_navigation") or "首页"
