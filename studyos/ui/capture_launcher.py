"""统一录入入口，只选择课程与已有录入流程。"""

import streamlit as st

from studyos.ui.components import render_empty_state, render_page_header
from studyos.ui.navigation import navigate


def _open_quick(course_id: int, mode: str) -> None:
    """将录入方式和课程交给现有快速录题页。"""
    st.session_state["selected_course_id"] = course_id
    st.session_state["quick_course"] = course_id
    st.session_state["capture_mode"] = mode
    st.session_state["quick_mode"] = "批量粘贴" if mode == "batch" else "单题录入"
    navigate("快速录题")


def _open_chat(course_id: int) -> None:
    """保留聊天导入的解析和人工确认流程。"""
    st.session_state["selected_course_id"] = course_id
    st.session_state["chat_import_course_id"] = course_id
    navigate("聊天记录导入")


def render_capture_launcher(courses: list) -> None:
    """先确定归属课程，再把用户送到对应的已有录入页。"""
    render_page_header("添加内容", "选择要保存的内容，随后检查并确认。")
    if not courses:
        render_empty_state("还没有课程", "请先在更多中创建课程或导入课表。")
        return

    course_by_id = {course.id: course for course in courses}
    target = st.session_state.get("capture_target_course")
    if target not in course_by_id and target is not None:
        st.session_state["capture_target_course"] = None
    with st.container(width=560):
        course_id = st.selectbox(
            "添加到课程 *", [None, *course_by_id],
            placeholder="请选择课程",
            format_func=lambda value: "请选择课程" if value is None else course_by_id[value].name,
            key="capture_target_course", persist_state="session",
        )
        st.button("图片 / 拍照题目", icon=":material/photo_camera:", type="primary",
                  key="capture_image", width="stretch", disabled=course_id is None,
                  on_click=_open_quick, args=(course_id, "image"))
        st.button("输入文字题目", icon=":material/edit_note:", key="capture_text",
                  width="stretch", disabled=course_id is None,
                  on_click=_open_quick, args=(course_id, "text"))
        st.button("导入 AI 对话 · 需预览确认", icon=":material/chat:", key="capture_chat",
                  width="stretch", disabled=course_id is None,
                  on_click=_open_chat, args=(course_id,))
        with st.expander("更多录入方式"):
            st.button("批量粘贴文字题", key="capture_batch", width="stretch",
                      disabled=course_id is None,
                      on_click=_open_quick, args=(course_id, "batch"))
