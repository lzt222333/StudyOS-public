"""快速录题与先预览后确认的批量录入。"""

import logging
import streamlit as st

from studyos.core.exceptions import StudyOSError
from studyos.importers.problem_text import parse_problem_text
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService
from studyos.services.problem_capture_service import ProblemCaptureService
from studyos.ui.messages import friendly_error
from studyos.ui.components import render_empty_state, render_page_header
from studyos.ui.navigation import navigate
from studyos.ui.classroom_page import record_classroom_creation


LOGGER = logging.getLogger(__name__)


def _save(service, course_id, metadata, mode):
    """提交回调在控件渲染前保存图片并清空输入。"""
    question = st.session_state.get("quick_question", "")
    upload_key = f"quick_images_{st.session_state.get('quick_upload_version', 0)}"
    files = st.session_state.get(upload_key) or []
    if not question.strip() and not files:
        st.session_state["quick_error"] = "请输入题目文字或上传至少一张题目图片。"
        return
    try:
        uploads = [ImageUpload(file.name, file.type, file.getvalue()) for file in files]
        attachment_service = ProblemAttachmentService(service._session_factory, service.storage)
        problem = ProblemCaptureService(service, attachment_service).capture(
            course_id=course_id, question=question, uploads=uploads,
            answer=st.session_state.get("quick_answer", ""), **metadata
        )
        record_classroom_creation(problem, "problem", service._session_factory)
    except StudyOSError as error:
        st.session_state["quick_error"] = friendly_error(error)
        return
    except Exception:
        LOGGER.exception("快速录题失败")
        st.session_state["quick_error"] = "保存失败，请稍后重试。"
        return
    st.session_state["quick_question"] = ""
    st.session_state["quick_answer"] = ""
    st.session_state["quick_upload_version"] = st.session_state.get("quick_upload_version", 0) + 1
    st.session_state["studyos_success"] = "题目已保存。"
    if mode == "mistake":
        st.session_state["mistake_prefill_problem_id"] = problem.id
        navigate("错题")


def render_quick_capture(course_service, point_service, problem_service):
    """只需课程与题目即可保存，元数据按课程保留。"""
    render_page_header("录入题目", "保存文字、截图或多图题目。")
    st.button("‹ 返回添加内容", on_click=navigate, args=("添加内容",))
    courses = {course.id: course for course in course_service.list_courses()}
    if not courses:
        render_empty_state("还没有课程", "请创建课程或导入课表后开始录题。")
        return
    if st.session_state.get("quick_course") not in courses:
        recent = st.session_state.get("selected_course_id")
        st.session_state["quick_course"] = recent if recent in courses else next(iter(courses))
    course_id = st.selectbox("课程 *", list(courses),
        format_func=lambda value: courses[value].name, key="quick_course",
        persist_state="session")
    st.session_state["selected_course_id"] = course_id
    mode = st.radio("录入方式", ["单题录入", "批量粘贴"], horizontal=True, key="quick_mode")
    if error := st.session_state.pop("quick_error", None):
        st.error(error)
    if mode == "单题录入":
        version = st.session_state.get("quick_upload_version", 0)
        def render_images() -> None:
            uploaded_files = st.file_uploader(
                "题目图片", type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True, key=f"quick_images_{version}",
            )
            for file in uploaded_files or []:
                try:
                    with st.container(width=560):
                        st.image(file.getvalue(), caption=file.name, width="stretch")
                except Exception:
                    st.warning(f"无法预览图片：{file.name}。保存时会检查文件内容。")

        def render_text() -> None:
            st.text_area("题目文字（可选）", height=180, key="quick_question", persist_state="session")
            st.text_area("答案（可选）", key="quick_answer", persist_state="session")

        if st.session_state.get("capture_mode") == "text":
            render_text()
            with st.expander("添加图片（可选）"):
                render_images()
        else:
            render_images()
            render_text()
    else:
        st.caption("用独占一行的 --- 分隔题目。可用“题目：”和“答案：”标签；无题目标签时整块作为题目。")
        st.text_area("粘贴题目", height=240, key="batch_text")
    points = {point.id: point for point in point_service.list_knowledge_points(course_id=course_id)}
    point_key = f"quick_knowledge_{course_id}"
    if st.session_state.get(point_key) not in points:
        st.session_state[point_key] = None
    with st.expander("更多选项"):
        point_id = st.selectbox("知识点（可选）", [None, *points],
            format_func=lambda value: "不关联知识点" if value is None else points[value].name,
            key=point_key, disabled=not points, persist_state="session")
        if not points:
            st.caption("暂未关联知识点，可稍后补充。")
        chapter = st.text_input("章节", key=f"quick_chapter_{course_id}", persist_state="session")
        difficulty = st.selectbox("难度", [1, 2, 3, 4, 5], index=2,
            key=f"quick_difficulty_{course_id}", persist_state="session")
        source = st.text_input("来源", key=f"quick_source_{course_id}", persist_state="session")
    metadata = dict(knowledge_point_id=point_id, chapter=chapter or None,
                    difficulty=difficulty, source=source or None)
    if mode == "单题录入":
        st.button("保存并继续录入", type="primary", width="stretch",
                  on_click=_save, args=(problem_service, course_id, metadata, "continue"))
        st.button("保存并加入错题本", width="stretch",
                  on_click=_save, args=(problem_service, course_id, metadata, "mistake"))
        with st.expander("其他保存方式"):
            st.button("保存", width="stretch",
                      on_click=_save, args=(problem_service, course_id, metadata, "save"))
    else:
        _render_batch(problem_service, course_id, metadata)


def _render_batch(service, course_id, metadata):
    """预览绑定正文和公共字段；任一变化均要求重新解析确认。"""
    snapshot = (st.session_state["batch_text"], course_id, metadata)
    if st.button("解析并预览", type="primary"):
        st.session_state["batch_preview"] = (snapshot, parse_problem_text(snapshot[0]))
        st.session_state["batch_version"] = st.session_state.get("batch_version", 0) + 1
    preview = st.session_state.get("batch_preview")
    if not preview:
        return
    if preview[0] != snapshot:
        st.info("内容或公共选项已变化，请重新解析并预览。")
        return
    candidates = preview[1]
    st.subheader(f"检测到 {len(candidates)} 道题")
    existing = {problem.question for problem in service.list_problems(course_id=course_id)}
    selected = []
    version = st.session_state["batch_version"]
    for index, candidate in enumerate(candidates):
        with st.container(border=True):
            selected.append(st.checkbox(f"导入第 {index + 1} 题", value=bool(candidate.question),
                disabled=not candidate.question, key=f"batch_select_{version}_{index}"))
            st.text(candidate.question or "题目为空，请修改原文后重新解析。")
            st.caption("有答案" if candidate.answer else "无答案")
            if candidate.answer:
                with st.expander("答案预览"):
                    st.text(candidate.answer)
            if candidate.question in existing:
                st.warning("可能重复：当前课程或本批次存在完全相同的题目。")
            existing.add(candidate.question)
    if st.button("确认导入", type="primary", disabled=not any(selected)):
        # 先消费本次预览，普通刷新不会重新执行已完成的导入。
        st.session_state.pop("batch_preview", None)
        created = failed = 0
        for index, (candidate, include) in enumerate(zip(candidates, selected)):
            if not include:
                continue
            try:
                problem = service.create_problem(course_id=course_id, question=candidate.question,
                    answer=candidate.answer, **metadata)
                record_classroom_creation(problem, "problem", service._session_factory)
                created += 1
            except Exception:
                LOGGER.exception("批量导入第 %s 题失败", index + 1)
                failed += 1
        st.session_state["studyos_success"] = f"成功：{created}；跳过：{len(candidates) - sum(selected)}；失败：{failed}"
        st.rerun()
