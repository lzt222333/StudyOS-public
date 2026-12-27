"""多个页面共用的轻量展示与危险操作确认。"""

import streamlit as st


def render_page_header(title: str, description: str) -> None:
    """统一一级页面的标题和简短说明。"""
    st.header(title)
    st.caption(description)


def render_empty_state(title: str, next_step: str) -> None:
    """空列表同时说明现状和下一步。"""
    st.markdown(f"**{title}**")
    st.caption(next_step)


def confirm_delete(
    kind: str,
    name: str,
    *,
    checkbox_key: str,
    button_key: str | None = None,
) -> bool:
    """先展示具体对象，再由勾选与二次点击确认删除。"""
    st.warning(f"确认删除{kind}“{name}”？")
    confirmed = st.checkbox("我已确认删除上述对象", key=checkbox_key)
    if st.button(f"删除{kind}", key=button_key, type="secondary"):
        if not confirmed:
            st.error("请先勾选确认删除。")
            return False
        return True
    return False
