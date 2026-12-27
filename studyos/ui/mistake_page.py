"""StudyOS 错题本 Streamlit 页面。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import logging

import streamlit as st

from studyos.core.exceptions import StudyOSError
from studyos.ui.messages import friendly_error
from studyos.ui.components import confirm_delete, render_empty_state, render_page_header
from studyos.database.models import Course, KnowledgePoint, Mistake, Problem
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.storage.attachment_storage import AttachmentStorage
from studyos.ui.problem_images import render_problem_images
from studyos.ui.ai_page import render_mistake_ai
from studyos.ui.classroom_page import record_classroom_creation


LOGGER = logging.getLogger(__name__)
DEFAULT_MISTAKE_TYPES = (
    "概念错误",
    "公式记错",
    "公式选择错误",
    "建模错误",
    "推导错误",
    "计算错误",
    "粗心",
    "题意理解错误",
    "知识点不会",
    "其他",
)


def _preview(text: str, maximum_length: int = 80) -> str:
    """将多行正文转换成适合列表显示的单行预览。"""

    normalized = " ".join(text.split())
    if len(normalized) <= maximum_length:
        return normalized
    return f"{normalized[:maximum_length]}..."


def _course_label(course: Course) -> str:
    """返回课程选择标签。"""

    return f"{course.name} (ID: {course.id})"


def _knowledge_point_label(point: KnowledgePoint) -> str:
    """返回包含课程信息的知识点选择标签。"""

    return f"{point.course.name} / {point.name} (ID: {point.id})"


def _problem_label(problem: Problem) -> str:
    """返回题目选择标签。"""

    return f"{_preview(problem.question, 55)} (ID: {problem.id})"


def _mistake_label(mistake: Mistake) -> str:
    """返回错题选择标签。"""

    type_label = mistake.mistake_type or "未分类"
    return f"#{mistake.id} [{type_label}] {_preview(mistake.problem.question, 45)}"


def _set_success(message: str) -> None:
    """保存跨 rerun 的一次性成功消息。"""

    st.session_state["studyos_success"] = message


def _run_action(action: Callable[[], object], success_message: str, *,
                event_kind: str | None = None, session_factory=None) -> None:
    """执行 Service 写操作，并将异常转换成友好提示。"""

    try:
        created = action()
        if event_kind is not None and session_factory is not None:
            record_classroom_creation(created, event_kind, session_factory)
    except StudyOSError as error:
        st.error(friendly_error(error))
    except Exception:
        LOGGER.exception("StudyOS 错题页面操作失败")
        st.error("操作失败，请查看启动终端中的日志。")
    else:
        _set_success(success_message)
        st.rerun()


def _mistake_type_options(mistakes: Sequence[Mistake]) -> list[str]:
    """合并默认错误类型与数据库中的自定义类型。"""

    custom_types = sorted(
        {
            mistake.mistake_type
            for mistake in mistakes
            if mistake.mistake_type
            and mistake.mistake_type not in DEFAULT_MISTAKE_TYPES
        }
    )
    return [*DEFAULT_MISTAKE_TYPES, *custom_types]


def mistake_table_rows(mistakes: Sequence[Mistake]) -> list[dict[str, object]]:
    """将错题模型转换成列表表格数据。"""

    return [
        {
            "题目": _preview(mistake.problem.question),
            "课程": mistake.problem.course.name,
            "知识点": (
                mistake.problem.knowledge_point.name
                if mistake.problem.knowledge_point is not None
                else "未关联"
            ),
            "错误类型": mistake.mistake_type or "未分类",
            "状态": "已解决" if mistake.resolved else "未解决",
            "复习次数": mistake.review_count,
            "ID": mistake.id,
        }
        for mistake in mistakes
    ]


def _render_mistake_details(
    mistake_service: MistakeService, mistake: Mistake,
    storage: AttachmentStorage | None = None,
) -> None:
    """显示错题完整内容与两个常用快捷操作。"""

    problem = mistake.problem
    st.subheader("错题详情")
    st.markdown("**题目**")
    st.text(problem.question)
    render_problem_images(problem, storage or AttachmentStorage())
    st.caption(f"{problem.course.name} · {mistake.mistake_type or '未分类'} · {'已解决' if mistake.resolved else '未解决'}")
    st.markdown("**我的答案**")
    st.text(mistake.my_answer or "-")
    st.markdown("**正确答案**")
    st.text(mistake.correct_answer or "-")
    st.markdown("**错误原因**")
    st.text(mistake.mistake_reason or "-")
    st.caption(f"已复习 {mistake.review_count} 次")

    if st.button("完成一次复习", key=f"mistake_increment_{mistake.id}",
                 icon=":material/add_task:", type="primary"):
        _run_action(
            lambda: mistake_service.increment_review_count(mistake.id),
            "复习次数已增加。",
        )
    status_label = "恢复为未解决" if mistake.resolved else "标记为已解决"
    if st.button(status_label, key=f"mistake_toggle_resolved_{mistake.id}",
                 icon=":material/undo:" if mistake.resolved else ":material/check_circle:"):
        _run_action(
            lambda: mistake_service.set_resolved(mistake.id, not mistake.resolved),
            "错题状态已更新。",
        )
    with st.expander("详细信息"):
        st.table({
            "知识点": problem.knowledge_point.name if problem.knowledge_point else "未关联",
            "创建时间": mistake.created_at.isoformat(sep=" ", timespec="seconds"),
            "更新时间": mistake.updated_at.isoformat(sep=" ", timespec="seconds"),
        }, border="horizontal", width="content")
    render_mistake_ai(mistake.id, mistake_service, storage)


def _open_mistake_detail(mistake_id: int) -> None:
    """打开一条错题的详情。"""

    st.session_state["mistake_detail_selection"] = mistake_id


def _render_mistake_book(
    knowledge_point_service: KnowledgePointService,
    mistake_service: MistakeService,
    courses: list[Course],
    all_mistakes: list[Mistake],
    storage: AttachmentStorage | None = None,
) -> Mistake | None:
    """渲染错题筛选、搜索、列表和详情。"""

    selected = next((mistake for mistake in all_mistakes
                     if mistake.id == st.session_state.get("mistake_detail_selection")), None)
    if selected is not None:
        st.button("← 返回错题列表", on_click=st.session_state.pop, args=("mistake_detail_selection",))
        _render_mistake_details(mistake_service, selected, storage)
        return selected
    st.session_state.pop("mistake_detail_selection", None)

    status = st.segmented_control(
        "状态", ["未解决", "已解决", "全部"], default="未解决",
        key="mistake_status", required=True, width="content", persist_state="session",
    )
    search = st.text_input(
        "搜索错题", type="search", live="500ms",
        placeholder="搜索题目、答案、错误类型或错误原因",
        key="mistake_search", persist_state="session",
    )
    courses_by_id = {course.id: course for course in courses}
    filter_course_options = [None, *courses_by_id]
    if st.session_state.get("mistake_filter_course") not in filter_course_options:
        st.session_state["mistake_filter_course"] = None
    with st.popover("筛选"):
        course_id = st.selectbox(
            "课程筛选", filter_course_options,
            format_func=lambda value: "全部课程" if value is None else courses_by_id[value].name,
            key="mistake_filter_course", persist_state="session",
        )
        knowledge_points = knowledge_point_service.list_knowledge_points(course_id=course_id)
        points_by_id = {point.id: point for point in knowledge_points}
        point_options = [None, *points_by_id]
        if st.session_state.get("mistake_filter_knowledge") not in point_options:
            st.session_state.pop("mistake_filter_knowledge", None)
        knowledge_point_id = st.selectbox(
            "知识点筛选", point_options,
            format_func=lambda value: "全部知识点" if value is None else _knowledge_point_label(points_by_id[value]),
            key="mistake_filter_knowledge", persist_state="session",
        )
        type_options: list[str | None] = [
            None,
            *_mistake_type_options(all_mistakes),
        ]
        if st.session_state.get("mistake_filter_type") not in type_options:
            st.session_state.pop("mistake_filter_type", None)
        mistake_type = st.selectbox(
            "错误类型",
            type_options,
            format_func=lambda value: "全部类型" if value is None else value,
            key="mistake_filter_type",
            persist_state="session",
        )

    resolved = {"未解决": False, "全部": None, "已解决": True}[status]
    mistakes = mistake_service.list_mistakes(
        course_id=course_id,
        knowledge_point_id=knowledge_point_id,
        mistake_type=mistake_type,
        resolved=resolved,
        search=search,
    )
    if not mistakes:
        render_empty_state("暂无错题记录", "可调整筛选，或从题目详情加入错题本。")
        return None

    st.caption(f"找到 {len(mistakes)} 条错题")
    for mistake in mistakes:
        st.button(_preview(mistake.problem.question, 90),
                  key=f"mistake_open_{mistake.id}",
                  on_click=_open_mistake_detail, args=(mistake.id,))
        st.caption(f"{mistake.problem.course.name} · {mistake.mistake_type or '未分类'} · 已复习 {mistake.review_count} 次")
        st.divider()
    return None


def _render_mistake_create(
    problem_service: ProblemService,
    mistake_service: MistakeService,
    courses: list[Course],
    all_mistakes: list[Mistake],
    storage: AttachmentStorage | None = None,
) -> None:
    """渲染从已有题目创建错题记录的表单。"""

    if not courses:
        render_empty_state("暂无课程", "请先创建课程或导入课表。")
        return

    courses_by_id = {course.id: course for course in courses}
    locked = st.session_state.get("mistake_locked_problem")
    with st.expander("已选课程和题目", expanded=locked is None):
        create_course_id = st.selectbox(
            "选择课程",
            list(courses_by_id),
            format_func=lambda value: _course_label(courses_by_id[value]),
            key="mistake_create_course",
            disabled=locked is not None,
        )
        problems = problem_service.list_problems(course_id=create_course_id)
        if not problems:
            render_empty_state("该课程暂无题目", "请先通过“＋ 添加内容”保存题目。")
            return

        problems_by_id = {problem.id: problem for problem in problems}
        problem_key = f"mistake_create_problem_{create_course_id}"
        if st.session_state.get(problem_key) not in problems_by_id:
            st.session_state.pop(problem_key, None)
        problem_id = st.selectbox(
            "选择题目",
            list(problems_by_id),
            format_func=lambda value: _problem_label(problems_by_id[value]),
            key=problem_key,
            disabled=locked is not None,
        )
        selected_problem = problems_by_id[problem_id]
    st.markdown("**题目正文**")
    st.text(selected_problem.question)
    render_problem_images(selected_problem, storage or AttachmentStorage())
    existing_count = len(mistake_service.list_mistakes(problem_id=problem_id))
    if existing_count:
        st.info(f"这道题已有 {existing_count} 条错题记录，仍可继续添加。")

    type_options: list[str | None] = [
        None,
        *_mistake_type_options(all_mistakes),
    ]
    with st.form(f"mistake_create_form_{problem_id}"):
        my_answer = st.text_area(
            "我的答案",
            height=160,
            key=f"mistake_create_my_answer_{problem_id}",
        )
        correct_answer = st.text_area(
            "正确答案",
            value=selected_problem.answer or "",
            height=160,
            key=f"mistake_create_correct_answer_{problem_id}",
        )
        mistake_type = st.selectbox(
            "错误类型",
            type_options,
            format_func=lambda value: "未分类" if value is None else value,
            accept_new_options=True,
            placeholder="选择或输入自定义错误类型",
            key=f"mistake_create_type_{problem_id}",
        )
        st.caption("可以从推荐分类中选择，也可以直接输入自定义错误类型。")
        mistake_reason = st.text_area(
            "错误原因",
            height=160,
            placeholder="记录真正导致这次错误的原因，而不仅仅写“粗心”。",
            key=f"mistake_create_reason_{problem_id}",
        )
        submitted = st.form_submit_button("保存到错题本", type="primary")

    if submitted:
        _run_action(
            lambda: mistake_service.create_mistake(
                problem_id=problem_id,
                my_answer=my_answer,
                correct_answer=correct_answer,
                mistake_type=mistake_type,
                mistake_reason=mistake_reason,
            ),
            "错题已记录。",
            event_kind="mistake",
            session_factory=mistake_service._session_factory,
        )


def _render_mistake_edit(
    mistake_service: MistakeService,
    mistakes: list[Mistake],
) -> None:
    """渲染错题局部信息修改表单。"""

    if not mistakes:
        st.caption("暂无可修改的错题记录。")
        return

    mistakes_by_id = {mistake.id: mistake for mistake in mistakes}
    selected_id = st.selectbox(
        "选择要修改的错题",
        list(mistakes_by_id),
        format_func=lambda value: _mistake_label(mistakes_by_id[value]),
        key="mistake_edit_selection",
    )
    selected = mistakes_by_id[selected_id]
    type_options: list[str | None] = [None, *_mistake_type_options(mistakes)]
    if selected.mistake_type not in type_options:
        type_options.append(selected.mistake_type)

    with st.form(f"mistake_edit_form_{selected.id}"):
        st.caption(
            f"关联题目：{_problem_label(selected.problem)}（本阶段不可修改）"
        )
        my_answer = st.text_area(
            "我的答案",
            value=selected.my_answer or "",
            height=160,
            key=f"mistake_edit_my_answer_{selected.id}",
        )
        correct_answer = st.text_area(
            "正确答案",
            value=selected.correct_answer or "",
            height=160,
            key=f"mistake_edit_correct_answer_{selected.id}",
        )
        current_type_index = type_options.index(selected.mistake_type)
        mistake_type = st.selectbox(
            "错误类型",
            type_options,
            index=current_type_index,
            format_func=lambda value: "未分类" if value is None else value,
            accept_new_options=True,
            key=f"mistake_edit_type_{selected.id}",
        )
        mistake_reason = st.text_area(
            "错误原因",
            value=selected.mistake_reason or "",
            height=160,
            key=f"mistake_edit_reason_{selected.id}",
        )
        review_count = st.number_input(
            "复习次数",
            min_value=0,
            value=selected.review_count,
            step=1,
            key=f"mistake_edit_review_count_{selected.id}",
        )
        resolved = st.checkbox(
            "已解决",
            value=selected.resolved,
            key=f"mistake_edit_resolved_{selected.id}",
        )
        submitted = st.form_submit_button("保存修改", type="primary")

    if submitted:
        _run_action(
            lambda: mistake_service.update_mistake(
                selected.id,
                my_answer=my_answer,
                correct_answer=correct_answer,
                mistake_type=mistake_type,
                mistake_reason=mistake_reason,
                review_count=int(review_count),
                resolved=resolved,
            ),
            "错题记录已修改。",
        )


def _render_mistake_delete(
    mistake_service: MistakeService,
    mistakes: list[Mistake],
) -> None:
    """渲染错题删除与确认区域。"""

    if not mistakes:
        st.caption("暂无可删除的错题记录。")
        return

    mistakes_by_id = {mistake.id: mistake for mistake in mistakes}
    selected_id = st.selectbox(
        "选择要删除的错题",
        list(mistakes_by_id),
        format_func=lambda value: _mistake_label(mistakes_by_id[value]),
        key="mistake_delete_selection",
    )
    selected = mistakes_by_id[selected_id]
    if confirm_delete("错题", _mistake_label(selected),
                      checkbox_key=f"mistake_delete_confirm_{selected.id}",
                      button_key=f"mistake_delete_{selected.id}"):
        _run_action(
            lambda: mistake_service.delete_mistake(selected.id),
            "错题记录已删除。",
        )


def _apply_problem_prefill(problem_service: ProblemService) -> bool:
    """在控件创建前应用题库快捷入口传来的题目。"""

    problem_id = st.session_state.pop("mistake_prefill_problem_id", None)
    if problem_id is None:
        problem_id = st.session_state.get("mistake_locked_problem")
    if not isinstance(problem_id, int):
        return False
    problem = problem_service.get_problem(problem_id)
    if problem is None:
        return False
    st.session_state["mistake_locked_problem"] = problem.id
    st.session_state["mistake_create_course"] = problem.course_id
    st.session_state[f"mistake_create_problem_{problem.course_id}"] = problem.id
    return True


def render_mistakes(
    course_service: CourseService,
    knowledge_point_service: KnowledgePointService,
    problem_service: ProblemService,
    mistake_service: MistakeService,
) -> None:
    """渲染以复习为主的错题本页面。"""

    prefilled = _apply_problem_prefill(problem_service)
    locked = st.session_state.get("mistake_locked_problem")
    if locked is not None and problem_service.get_problem(locked) is None:
        st.session_state.pop("mistake_locked_problem", None)
        locked = None
    render_page_header("错题", "先复习未解决的错题，也可以查看全部记录。")
    courses = course_service.list_courses()
    all_mistakes = mistake_service.list_mistakes()
    if prefilled or locked is not None:
        st.session_state["mistake_create_mode"] = True
    if st.session_state.get("mistake_create_mode"):
        if st.button("← 返回错题列表"):
            st.session_state["mistake_create_mode"] = False
            st.session_state.pop("mistake_locked_problem", None)
            st.rerun()
        if locked is not None and st.button("改选其他题目"):
            st.session_state.pop("mistake_locked_problem", None)
            st.rerun()
        _render_mistake_create(
            problem_service, mistake_service, courses, all_mistakes,
            problem_service.storage,
        )
        return

    selected = _render_mistake_book(
        knowledge_point_service, mistake_service, courses, all_mistakes,
        problem_service.storage,
    )
    with st.expander("更多操作"):
        st.button("＋ 新增错题", on_click=st.session_state.__setitem__,
                  args=("mistake_create_mode", True))
        if selected is not None:
            edit_tab, delete_tab = st.tabs(["编辑错题", "删除错题"])
            with edit_tab:
                _render_mistake_edit(mistake_service, [selected])
            with delete_tab:
                _render_mistake_delete(mistake_service, [selected])
