"""题库、课程工作区和错题本共用的原题图片展示。"""

import logging

import streamlit as st

from studyos.database.models import Problem
from studyos.storage.attachment_storage import AttachmentStorage


LOGGER = logging.getLogger(__name__)


def render_problem_images(problem: Problem, storage: AttachmentStorage) -> None:
    """按上传顺序显示原图，不因文件丢失让页面崩溃。"""

    if not problem.attachments:
        return
    st.markdown("**题目图片**")
    for attachment in problem.attachments:
        try:
            path = storage.resolve(attachment.file_path)
            if path.is_file():
                with st.container(width=640):
                    st.image(str(path), caption=attachment.original_filename, width="stretch")
            else:
                st.warning(f"图片文件已丢失：{attachment.original_filename}")
        except Exception:
            LOGGER.warning("读取题目图片失败：%s", attachment.file_path, exc_info=True)
            st.warning(f"无法显示图片：{attachment.original_filename}")
