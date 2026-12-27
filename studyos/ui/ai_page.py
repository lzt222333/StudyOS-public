"""AI 问答和人工确认建议的 Streamlit 交互。"""

import logging

import streamlit as st

from studyos.ai.config import load_ai_settings
from studyos.ai.context import ContextBuilder, IMAGE_LIMIT
from studyos.ai.factory import create_provider
from studyos.ai.photo_ask import (
    PhotoImageContext, TooManyPhotoImagesError, add_photo_images, image_fingerprint,
    remove_photo_image,
)
from studyos.ai.provider import AIError, AIProvider, friendly_ai_error
from studyos.ai.proposals import apply_mistake_proposal, apply_problem_proposal
from studyos.ai.workflows import ask_studyos, diagnose_mistake, organize_problem
from studyos.core.config import load_settings
from studyos.core.exceptions import AttachmentValidationError, StudyOSError
from studyos.services.problem_attachment_service import ImageUpload
from studyos.services.course_service import CourseService
from studyos.services.classroom_session_service import ClassroomSessionService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.ui.messages import friendly_error
from studyos.ui.navigation import navigate


LOGGER = logging.getLogger(__name__)
QUICK_QUESTIONS = (
    "我现在应该重点学什么？", "总结这门课目前的学习状态",
    "分析这门课的未解决错题", "帮我梳理现有知识结构",
)


def _provider(settings=None) -> AIProvider | None:
    """测试可注入 Fake；正常运行只使用环境配置。"""
    injected = st.session_state.get("ai_provider")
    if injected is not None:
        return injected
    return create_provider(settings or load_ai_settings())


def _builder(courses: CourseService, points: KnowledgePointService,
             problems: ProblemService, mistakes: MistakeService) -> ContextBuilder:
    return ContextBuilder(courses, points, problems, mistakes)


def _error(error: Exception) -> None:
    if isinstance(error, AIError):
        st.error(friendly_ai_error(error))
    elif isinstance(error, StudyOSError):
        st.error(friendly_error(error))
    else:
        LOGGER.exception("StudyOS AI 操作失败", exc_info=error)
        st.error("AI 操作失败，请查看启动终端中的日志。")


def open_course_ai(course_id: int) -> None:
    """课程工作区进入统一 AI 页面。"""
    navigate("StudyOS AI")
    st.session_state["ai_scope"] = f"course:{course_id}"


def _render_photo_images(scope: str) -> PhotoImageContext:
    """相机与相册共用当前图片组，并识别 Streamlit 重跑留下的旧输入。"""
    state_key = f"ai_photo_context_{scope}"
    seen_key = f"ai_photo_seen_{scope}"
    revision_key = f"ai_photo_widget_revision_{scope}"
    current = st.session_state.setdefault(state_key, PhotoImageContext())
    revision = st.session_state.setdefault(revision_key, 0)
    max_mb = load_settings().attachments.max_image_mb
    st.subheader("图片提问")
    camera = st.camera_input("📷 拍照", key=f"ai_camera_{scope}_{revision}")
    uploaded = st.file_uploader(
        "上传图片 / 相册 / 截图", type=["jpg", "jpeg", "png", "webp"],
        accept_multiple_files=True, max_upload_size=max_mb,
        key=f"ai_upload_{scope}_{revision}",
    )
    st.caption(f"支持 JPEG、PNG、WEBP；每张最多 {max_mb} MB，当前最多 4 张。")
    seen = st.session_state.get(seen_key, {"camera": None, "uploads": ()})
    camera_data = camera.getvalue() if camera is not None else None
    camera_digest = image_fingerprint(camera_data) if camera_data is not None else None
    upload_data = [(item, item.getvalue()) for item in uploaded or []]
    upload_digests = tuple(image_fingerprint(data) for _, data in upload_data)
    incoming = []
    if camera_data is not None and camera_digest != seen["camera"]:
        incoming.append(ImageUpload(camera.name or "photo.jpg", camera.type, camera_data))
    old_uploads = set(seen["uploads"])
    incoming += [ImageUpload(item.name, item.type, data)
                 for (item, data), digest in zip(upload_data, upload_digests)
                 if digest not in old_uploads]
    st.session_state[seen_key] = {"camera": camera_digest, "uploads": upload_digests}
    if incoming:
        try:
            current = add_photo_images(current, incoming)
        except (AttachmentValidationError, TooManyPhotoImagesError) as error:
            st.error(str(error))
        else:
            st.session_state[state_key] = current
    if current.images:
        st.markdown("**当前 AI 图片**")
        for index, image in enumerate(current.images):
            st.caption(f"{index + 1}. {image.filename}")
            st.image(image.data, width="stretch")
            if st.button(f"删除第 {index + 1} 张", key=f"ai_photo_remove_{scope}_{index}"):
                st.session_state[state_key] = remove_photo_image(current, index)
                st.rerun()
        st.caption("这组图片会随当前对话的后续问题继续发送给 AI；清除图片后停止发送。")
        if st.button("清除全部图片", key=f"ai_photo_clear_{scope}"):
            st.session_state[state_key] = PhotoImageContext()
            st.session_state[revision_key] = revision + 1
            st.session_state.pop(seen_key, None)
            st.rerun()
        if scope == "global":
            st.info("建议选择课程，这样 AI 可以结合对应的学习记忆回答。")
    return current


def render_ai_page(courses: CourseService, points: KnowledgePointService,
                   problems: ProblemService, mistakes: MistakeService) -> None:
    """全局和课程共用问答页面，对话只在当前 Session。"""
    st.header("StudyOS AI")
    st.info("使用 AI 时，本次分析所需的题目、知识点、错题或图片会发送给配置的 AI Provider。课堂外对话不会永久保存；课堂内成功问答会暂存精简文字，生成总结后清理回答正文。图片不会保存为课堂事件。")
    settings = load_ai_settings()
    st.caption(f"AI Provider：{settings.provider_label} · API Key：{'已配置' if settings.api_key else '未配置'} · Model：{settings.model or '未配置'}")
    try:
        provider = _provider(settings)
    except AIError as error:
        _error(error)
        return
    if provider is None:
        st.warning(settings.missing_key_message if not settings.api_key else "AI 模型尚未配置。")
        st.caption(f"请按 README.md 设置 {settings.credential_name} 和 STUDYOS_AI_MODEL，然后重启 StudyOS。")
        return
    course_list = courses.list_courses()
    scopes = ["global", *(f"course:{course.id}" for course in course_list)]
    classroom = ClassroomSessionService(courses._session_factory)
    active_classroom = classroom.get_active_session()
    if active_classroom is not None:
        if st.session_state.get("ai_classroom_auto_scope_id") != active_classroom.id:
            st.session_state["ai_scope"] = f"course:{active_classroom.course_id}"
            st.session_state["ai_classroom_auto_scope_id"] = active_classroom.id
        st.caption(f"课堂进行中：{active_classroom.course_name}。问答成功后会记录为本节课堂事件。")
    if st.session_state.get("ai_scope") not in scopes:
        st.session_state["ai_scope"] = "global"
    labels = {"global": "全局", **{f"course:{course.id}": course.name for course in course_list}}
    scope = st.selectbox("问答范围", scopes, format_func=lambda value: labels[value], key="ai_scope")
    history_key = f"ai_history_{scope}"
    history = st.session_state.setdefault(history_key, [])
    if st.button("清空对话", key="ai_clear_chat"):
        st.session_state[history_key] = []
        st.rerun()
    for turn in history:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])
            if turn.get("evidence"):
                st.caption("依据 StudyOS 数据：" + "；".join(turn["evidence"]))
            if turn.get("limitations"):
                st.caption("局限：" + "；".join(turn["limitations"]))
    photo_context = _render_photo_images(scope)
    quick = None
    if scope != "global" and not history and not photo_context.images:
        for index, question in enumerate(QUICK_QUESTIONS):
            if st.button(question, key=f"ai_quick_{index}"):
                quick = question
    pending_key = f"ai_pending_question_{scope}"
    submitted = st.chat_input("问 StudyOS……") or quick
    if submitted:
        st.session_state[pending_key] = submitted
    pending = st.session_state.get(pending_key)
    retry = False
    if pending and not submitted:
        st.caption("上次问题尚未完成，可以直接重试。")
        retry = st.button("重试上次问题", key=f"ai_retry_{scope}")
    question = submitted or (pending if retry else None)
    if not question:
        return
    try:
        builder = _builder(courses, points, problems, mistakes)
        if photo_context.images:
            course_id = None if scope == "global" else int(scope.split(":", 1)[1])
            context = builder.build_photo_context(course_id).model_copy(update={
                "images": list(photo_context.images),
                "attachment_count": len(photo_context.images),
            })
        else:
            context = (builder.build_global_context() if scope == "global"
                       else builder.build_course_context(int(scope.split(":", 1)[1])))
        recent = [{"role": turn["role"], "content": turn["content"]} for turn in history[-20:]]
        with st.spinner("正在分析图片……" if photo_context.images else "正在回答……"):
            answer = ask_studyos(provider, context, question, recent)
    except Exception as error:
        _error(error)
        return
    st.session_state.pop(pending_key, None)
    evidence = [item.label for item in context.evidence(answer.evidence_keys)]
    st.session_state[history_key] = (history + [
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer.answer,
         "evidence": evidence, "limitations": answer.limitations},
    ])[-20:]
    if active_classroom is not None and scope == f"course:{active_classroom.course_id}":
        try:
            classroom.record_ai_exchange(active_classroom.course_id, question,
                                         answer.answer, len(photo_context.images))
        except Exception:
            LOGGER.exception("课堂 AI 问答事件记录失败")
            st.warning("AI 已回答，但本轮课堂记录失败；请稍后核对课堂总结。")
    st.rerun()


def _image_notice(context) -> None:
    if context.attachment_count > IMAGE_LIMIT:
        st.info(f"本次 AI 分析将使用前 {IMAGE_LIMIT} 张图片。该题共有 {context.attachment_count} 张附件。")


def render_problem_ai(problem_id: int, problem_service: ProblemService) -> None:
    """题目详情中的生成、编辑、取消和确认写入。"""
    st.subheader("AI 整理")
    try:
        provider = _provider()
    except AIError as error:
        _error(error)
        return
    if provider is None:
        st.caption("AI 尚未配置。")
        return
    factory = problem_service._session_factory
    point_service = KnowledgePointService(factory)
    builder = _builder(CourseService(factory), point_service,
                       problem_service, MistakeService(factory))
    state_key = f"ai_problem_proposal_{problem_id}"
    if st.button("AI 整理", key=f"ai_organize_{problem_id}"):
        try:
            proposal, context = organize_problem(provider, builder, problem_id)
            st.session_state[state_key] = proposal
            st.session_state[f"{state_key}_context"] = context
        except Exception as error:
            _error(error)
    proposal = st.session_state.get(state_key)
    if proposal is None:
        return
    context = st.session_state[f"{state_key}_context"]
    _image_notice(context)
    st.markdown("**AI 建议（保存前可修改）**")
    if proposal.summary:
        st.write("摘要：" + proposal.summary)
    for rationale in proposal.rationale:
        st.caption("依据：" + rationale)
    for uncertainty in proposal.uncertainties:
        st.caption("不确定：" + uncertainty)
    if proposal.related_concepts:
        st.caption("相关概念（仅供参考）：" + "、".join(proposal.related_concepts))
    problem = problem_service.get_problem(problem_id)
    if problem is None:
        st.error("题目已不存在。")
        return
    suggested_id = proposal.suggested_primary_knowledge_point_id
    valid_point = point_service.get_knowledge_point(suggested_id) if suggested_id else None
    if valid_point is not None and valid_point.course_id != problem.course_id:
        valid_point = None
        st.warning("AI 建议的知识点不属于当前课程，已拒绝。")
    with st.form(f"ai_problem_form_{problem_id}"):
        use_chapter = st.checkbox("采用章节", value=proposal.suggested_chapter is not None)
        chapter = st.text_input("章节", value=proposal.suggested_chapter or "")
        valid_difficulty = (proposal.suggested_difficulty
                            if type(proposal.suggested_difficulty) is int
                            and 1 <= proposal.suggested_difficulty <= 5 else 3)
        use_difficulty = st.checkbox("采用难度", value=proposal.suggested_difficulty is not None)
        difficulty = st.number_input("难度", min_value=1, max_value=5, value=valid_difficulty)
        new_point = proposal.suggested_new_primary_knowledge_point
        use_point = st.checkbox("采用主要知识点", value=valid_point is not None or new_point is not None)
        point_options = [None, *[p.id for p in point_service.list_knowledge_points(course_id=problem.course_id)]]
        suggested_choice = valid_point.id if valid_point is not None else None
        point_id = st.selectbox("现有主要知识点", point_options,
                                index=point_options.index(suggested_choice),
                                format_func=lambda value: "不选择现有知识点" if value is None else
                                point_service.get_knowledge_point(value).name)
        create_new = st.checkbox("创建新知识点", value=new_point is not None)
        new_name = st.text_input("新知识点名称", value=new_point.name if new_point else "") if create_new else ""
        new_chapter = st.text_input("新知识点章节", value=new_point.chapter or "" if new_point else "") if create_new else ""
        new_description = st.text_area("新知识点描述", value=new_point.description or "" if new_point else "") if create_new else ""
        new_importance = st.number_input("新知识点重要程度", min_value=1, max_value=5,
                                         value=new_point.importance if new_point and 1 <= new_point.importance <= 5 else 3) if create_new else 3
        if create_new:
            st.warning(f"确认后将创建知识点：{new_name or '未填写'}")
        apply = st.form_submit_button("应用选择的建议", type="primary")
    if st.button("取消建议", key=f"ai_problem_cancel_{problem_id}"):
        st.session_state.pop(state_key, None)
        st.rerun()
    if apply:
        try:
            from studyos.ai.proposals import NewKnowledgePointProposal
            new_proposal = (NewKnowledgePointProposal(name=new_name, chapter=new_chapter or None,
                description=new_description or None, importance=new_importance) if create_new and use_point else None)
            apply_problem_proposal(problem_id, problem_service, point_service,
                chapter=chapter or None, difficulty=int(difficulty), knowledge_point_id=point_id,
                new_point=new_proposal, use_chapter=use_chapter, use_difficulty=use_difficulty,
                use_point=use_point)
        except Exception as error:
            _error(error)
        else:
            st.session_state.pop(state_key, None)
            st.session_state["studyos_success"] = "已应用选中的 AI 建议。"
            st.rerun()


def render_mistake_ai(mistake_id: int, mistake_service: MistakeService,
                      storage=None) -> None:
    """错题详情中的分析、预览和有限字段确认。"""
    st.subheader("AI 分析错误")
    try:
        provider = _provider()
    except AIError as error:
        _error(error)
        return
    if provider is None:
        st.caption("AI 尚未配置。")
        return
    factory = mistake_service._session_factory
    problem_service = ProblemService(factory, storage)
    builder = _builder(CourseService(factory), KnowledgePointService(factory),
                       problem_service, mistake_service)
    state_key = f"ai_mistake_proposal_{mistake_id}"
    if st.button("AI 分析错误", key=f"ai_diagnose_{mistake_id}"):
        try:
            proposal, context = diagnose_mistake(provider, builder, mistake_id)
            st.session_state[state_key] = proposal
            st.session_state[f"{state_key}_context"] = context
        except Exception as error:
            _error(error)
    proposal = st.session_state.get(state_key)
    if proposal is None:
        return
    context = st.session_state[f"{state_key}_context"]
    _image_notice(context)
    st.markdown("**AI 建议（保存前可修改）**")
    st.write(proposal.diagnosis)
    if proposal.related_concepts:
        st.caption("相关概念：" + "、".join(proposal.related_concepts))
    if proposal.next_steps:
        st.markdown("下一步建议：" + "；".join(proposal.next_steps))
    if proposal.evidence_keys:
        st.caption("依据 StudyOS 数据：" + "；".join(
            item.label for item in context.evidence(proposal.evidence_keys)))
    for uncertainty in proposal.uncertainties:
        st.caption("不确定：" + uncertainty)
    with st.form(f"ai_mistake_form_{mistake_id}"):
        use_type = st.checkbox("采用错误类型", value=proposal.suggested_mistake_type is not None)
        mistake_type = st.text_input("错误类型", value=proposal.suggested_mistake_type or "")
        use_reason = st.checkbox("采用错误原因", value=proposal.suggested_mistake_reason is not None)
        mistake_reason = st.text_area("错误原因", value=proposal.suggested_mistake_reason or "")
        apply = st.form_submit_button("应用选择的建议", type="primary")
    if st.button("取消建议", key=f"ai_mistake_cancel_{mistake_id}"):
        st.session_state.pop(state_key, None)
        st.rerun()
    if apply:
        try:
            apply_mistake_proposal(mistake_id, mistake_service,
                mistake_type=mistake_type or None, mistake_reason=mistake_reason or None,
                use_type=use_type, use_reason=use_reason)
        except Exception as error:
            _error(error)
        else:
            st.session_state.pop(state_key, None)
            st.session_state["studyos_success"] = "已应用选中的 AI 建议。"
            st.rerun()
