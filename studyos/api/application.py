"""受限能力、意图路由和一次性写入提案。"""

import base64
import binascii
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from studyos.ai.context import ContextBuilder
from studyos.ai.provider import AIError, AIProvider
from studyos.ai.types import AIRequest, AIImage
from studyos.ai.workflows import ask_studyos, summarize_classroom
from studyos.core.config import load_settings
from studyos.core.exceptions import AttachmentValidationError, ValidationError
from studyos.services.classroom_session_service import ClassroomSessionService
from studyos.services.course_service import CourseService
from studyos.services.conversation_service import ConversationService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_attachment_service import ImageUpload, ProblemAttachmentService, validate_image_upload
from studyos.services.problem_capture_service import ProblemCaptureService
from studyos.services.problem_service import ProblemService
from studyos.api.contracts import (AIInteractionResponse, ActiveContext, Confirmation,
                                   EditRequest, Entity, ImageInput, InteractionRequest, UIAction)


class ProblemDraft(BaseModel):
    question: str = Field(min_length=1)
    chapter: str | None = None
    knowledge_point_id: int | None = None
    difficulty: int = Field(default=3, ge=1, le=5)
    answer: str | None = None


class MistakeDraft(BaseModel):
    mistake_type: str | None = None
    mistake_reason: str | None = None


@dataclass
class PendingProposal:
    kind: str
    data: dict
    expires_at: float


class ProposalStore:
    """进程内短期提案；确认时原子取走，不接受客户端字段。"""

    def __init__(self, ttl_seconds: int = 600) -> None:
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, PendingProposal] = {}
        self._lock = threading.Lock()

    def put(self, kind: str, data: dict) -> str:
        with self._lock:
            now = time.monotonic()
            self._items = {key: item for key, item in self._items.items() if item.expires_at > now}
            key = uuid4().hex
            self._items[key] = PendingProposal(kind, data, now + self.ttl_seconds)
            return key

    def take(self, key: str) -> PendingProposal:
        with self._lock:
            item = self._items.pop(key, None)
        if item is None or item.expires_at <= time.monotonic():
            raise ValidationError("确认已失效，请重新提出请求。")
        return item

    def peek(self, key: str) -> PendingProposal:
        with self._lock:
            item = self._items.get(key)
        if item is None or item.expires_at <= time.monotonic():
            raise ValidationError("确认已失效，请重新提出请求。")
        return item


def decode_images(inputs: list[ImageInput]) -> list[ImageUpload]:
    if len(inputs) > 4:
        raise ValidationError("一次最多提供 4 张图片。")
    if not inputs:
        return []
    settings = load_settings().attachments
    # Check the entire batch before allocating any decoded buffers. Padding
    # still makes the decoded byte check in validate_image_upload necessary.
    max_bytes = settings.max_image_mb * 1024 * 1024
    max_chars = 4 * ((max_bytes + 2) // 3)
    if any(len(image.data_base64) > max_chars for image in inputs):
        raise AttachmentValidationError(f"图片超过 {settings.max_image_mb} MB。")
    uploads = []
    for index, image in enumerate(inputs, start=1):
        try:
            data = base64.b64decode(image.data_base64, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValidationError("图片编码无效。") from error
        upload = ImageUpload(image.filename, image.content_type, data)
        validate_image_upload(upload, settings, display_name=f"第 {index} 张图片")
        uploads.append(upload)
    return uploads


class StudyOSCapabilities:
    """只向应用层开放已存在的业务服务，不暴露数据库会话。"""

    def __init__(self, session_factory: Callable[[], Session], attachment_service: ProblemAttachmentService | None = None) -> None:
        self.courses = CourseService(session_factory)
        self.points = KnowledgePointService(session_factory)
        self.problems = ProblemService(session_factory)
        self.mistakes = MistakeService(session_factory)
        self.memory = MemoryService(session_factory)
        self.classroom = ClassroomSessionService(session_factory)
        self.attachments = attachment_service or ProblemAttachmentService(session_factory)
        self.conversations = ConversationService(session_factory, storage=self.attachments.storage)
        self.capture = ProblemCaptureService(self.problems, self.attachments)
        self.context = ContextBuilder(self.courses, self.points, self.problems, self.mistakes, self.memory)


class StudyOSApplication:
    def __init__(self, capabilities: StudyOSCapabilities, provider: AIProvider | None,
                 proposals: ProposalStore | None = None) -> None:
        self.c = capabilities
        self.provider = provider
        self.proposals = proposals or ProposalStore()

    def active_context(self) -> ActiveContext:
        active = self.c.classroom.get_active_session()
        if active is None:
            return ActiveContext()
        elapsed = max(0, int((datetime.now(timezone.utc) - active.started_at).total_seconds() // 60))
        return ActiveContext(course_id=active.course_id, course_name=active.course_name,
                             classroom_id=active.id, classroom_minutes=elapsed)

    def _course(self, text: str, requested_id: int | None, active: ActiveContext):
        if active.course_id is not None:
            return self.c.courses.get_course(active.course_id)
        courses = self.c.courses.list_courses()
        exact = [course for course in courses if course.name in text]
        if len(exact) == 1:
            return exact[0]
        if requested_id is not None:
            return self.c.courses.get_course(requested_id)
        names = [course for course in courses if course.name.replace("基础", "") in text and len(course.name) > 2]
        if len(names) == 1:
            return names[0]
        points = [point for point in self.c.points.list_knowledge_points()
                  if len(point.name) >= 2 and point.name in text]
        point_courses = {point.course_id for point in points}
        return self.c.courses.get_course(point_courses.pop()) if len(point_courses) == 1 else None

    def _proposal(self, kind: str, data: dict, title: str, preview: dict,
                  context: ActiveContext | None = None) -> AIInteractionResponse:
        key = self.proposals.put(kind, data)
        return AIInteractionResponse(message=title, confirmation=Confirmation(
            proposal_id=key, type=kind, title=title, preview=preview),
            ui_actions=[UIAction(type="CONFIRM_PROPOSAL")], active_context=context or self.active_context())

    def interact(self, request: InteractionRequest) -> AIInteractionResponse:
        text = request.text.strip()
        active = self.active_context()
        uploads = decode_images(request.images)
        course = self._course(text, request.active_course_id, active)
        response_context = active if active.classroom_id is not None or course is None else ActiveContext(
            course_id=course.id, course_name=course.name)
        if re.search(r"下课了|结束.{0,4}课堂|下课吧", text):
            if active.classroom_id is None:
                return AIInteractionResponse(message="当前没有进行中的课堂。", active_context=active)
            return self._proposal("end_classroom", {"session_id": active.classroom_id},
                                  f"结束{active.course_name}课堂并生成本节总结？",
                                  {"课程": active.course_name or "", "操作": "结束并总结"})
        if re.search(r"开始.{0,20}课堂|上课了", text):
            if active.classroom_id is not None:
                return AIInteractionResponse(message=f"{active.course_name}课堂已在进行中。", active_context=active)
            if course is None:
                return AIInteractionResponse(message="要开始哪门课程的课堂？", active_context=active)
            session = self.c.classroom.start_session(course.id)
            return AIInteractionResponse(message=f"{course.name}课堂已开始。", active_context=self.active_context())
        if re.search(r"(把|帮我).{0,10}(题|这道).{0,10}(记|存)|保存.{0,4}题", text):
            if course is None:
                return AIInteractionResponse(message="这道题属于哪门课程？", active_context=active)
            if not uploads and not request.conversation_context:
                return AIInteractionResponse(message="请先发题目文字或照片。", active_context=active)
            history = request.conversation_context[-6:]
            question = next((turn.get("content", "") for turn in reversed(history)
                             if turn.get("role") == "user" and turn.get("content", "").strip()), "")
            draft = ProblemDraft(question=question or "图片题目")
            if self.provider is not None:
                context = self.c.context.build_photo_context(course.id)
                context.images = [AIImage(filename=u.filename, mime_type=u.content_type or "", data=u.data) for u in uploads]
                context.attachment_count = len(uploads)
                draft = self.provider.generate_structured(AIRequest(
                    instructions="只从当前图片和对话提取题面与可辨认章节。不得虚构看不清的内容。知识点 ID 只有在 StudyOS Facts 明确匹配时才能填写。难度为 1 到 5。输出结构化建议，不写数据库。",
                    prompt=f"用户请求保存题目。最近对话：{history}", context=context), ProblemDraft)
            if draft.knowledge_point_id is not None:
                point = self.c.points.get_knowledge_point(draft.knowledge_point_id)
                if point is None or point.course_id != course.id:
                    draft.knowledge_point_id = None
            data = {"course_id": course.id, "draft": draft.model_dump(), "uploads": uploads}
            point = self.c.points.get_knowledge_point(draft.knowledge_point_id) if draft.knowledge_point_id else None
            return self._proposal("problem", data, "保存题目", {"课程": course.name,
                "题目": draft.question, "章节": draft.chapter, "知识点": point.name if point else None,
                "难度": draft.difficulty, "答案": draft.answer}, response_context)
        if re.search(r"(这|此).{0,4}题.{0,8}(错|做错)|我的错题|记录.{0,4}错误", text):
            problem_id = (request.active_entity or {}).get("problem_id")
            if problem_id is None:
                return AIInteractionResponse(message="请先保存这道题，再告诉我它是错题。", active_context=active)
            problem = self.c.problems.get_problem(problem_id)
            if problem is None:
                raise ValidationError("题目不存在。")
            draft = MistakeDraft()
            if self.provider is not None:
                context = self.c.context.build_problem_context(problem_id)
                draft = self.provider.generate_structured(AIRequest(
                    instructions="根据用户明确表示做错题以及现有题目事实，提出谨慎的错误类型和原因。无法判断则留空。不得修改复习次数、解决状态或掌握度。",
                    prompt=text, context=context), MistakeDraft)
            return self._proposal("mistake", {"problem_id": problem_id, "draft": draft.model_dump()},
                                  "保存错题", {"题目": problem.question[:160], "错误类型": draft.mistake_type,
                                             "可能原因": draft.mistake_reason}, response_context)
        if self.provider is None:
            raise ValidationError("AI 尚未配置。")
        course_id = course.id if course else None
        context = (self.c.context.build_photo_context(course_id) if uploads else
                   self.c.context.build_course_context(course_id) if course_id else
                   self.c.context.build_global_context())
        context.images = [AIImage(filename=u.filename, mime_type=u.content_type or "", data=u.data) for u in uploads]
        context.attachment_count = len(uploads)
        history = [{"role": turn["role"], "content": turn["content"]} for turn in request.conversation_context
                   if turn.get("role") in {"user", "assistant"} and isinstance(turn.get("content"), str)]
        answer = ask_studyos(self.provider, context, text, history)
        if active.classroom_id is not None:
            self.c.classroom.record_ai_exchange(active.course_id, text, answer.answer, len(uploads))
        return AIInteractionResponse(message=answer.answer, active_context=response_context, limitations=answer.limitations)

    def confirm(self, proposal_id: str) -> AIInteractionResponse:
        item = self.proposals.take(proposal_id)
        if item.kind == "end_classroom":
            snapshot = self.c.classroom.get_session(item.data["session_id"])
            if snapshot is None or not snapshot.active:
                raise ValidationError("课堂已结束。")
            if self.provider is None:
                raise ValidationError("AI 尚未配置，暂不能生成课堂总结。")
            ended = self.c.classroom.end_session(snapshot.id)
            return self._generate_class_summary(ended.id)
        if item.kind == "problem":
            data = item.data
            draft = ProblemDraft.model_validate(data["draft"])
            problem = self.c.capture.capture(course_id=data["course_id"], question=draft.question,
                uploads=data["uploads"], chapter=draft.chapter,
                knowledge_point_id=draft.knowledge_point_id, difficulty=draft.difficulty, answer=draft.answer)
            self.c.classroom.record_problem_created(problem.id)
            return AIInteractionResponse(message="题目已保存。", entities=[Entity(type="problem", id=problem.id,
                title=problem.question[:160])], ui_actions=[UIAction(type="OPEN_PROBLEM", entity_id=problem.id),
                UIAction(type="CLEAR_ATTACHMENTS")], active_context=self.active_context() if self.active_context().classroom_id
                else ActiveContext(course_id=problem.course_id, course_name=problem.course.name))
        if item.kind == "mistake":
            draft = MistakeDraft.model_validate(item.data["draft"])
            mistake = self.c.mistakes.create_mistake(item.data["problem_id"],
                mistake_type=draft.mistake_type, mistake_reason=draft.mistake_reason)
            self.c.classroom.record_mistake_created(mistake.id)
            return AIInteractionResponse(message="错题已保存。", entities=[Entity(type="mistake", id=mistake.id,
                title=mistake.problem.question[:160])], ui_actions=[UIAction(type="OPEN_MISTAKE", entity_id=mistake.id)],
                active_context=self.active_context() if self.active_context().classroom_id else ActiveContext(
                    course_id=mistake.problem.course_id, course_name=mistake.problem.course.name))
        raise ValidationError("提案类型无效。")

    def retry_class_summary(self, session_id: int) -> AIInteractionResponse:
        snapshot = self.c.classroom.get_session(session_id)
        if snapshot is None or snapshot.active:
            raise ValidationError("课堂尚未结束或不存在。")
        if snapshot.summary is not None:
            raise ValidationError("课堂总结已生成。")
        return self._generate_class_summary(session_id)

    def _generate_class_summary(self, session_id: int) -> AIInteractionResponse:
        ended = self.c.classroom.get_session(session_id)
        if self.provider is None:
            raise ValidationError("AI 尚未配置，暂不能生成课堂总结。")
        try:
            summary = summarize_classroom(self.provider, self.c.context.build_classroom_context(ended))
        except AIError:
            return AIInteractionResponse(message="课堂已结束，但总结生成失败。请重试。",
                summary_retry_session_id=session_id,
                ui_actions=[UIAction(type="CLEAR_ATTACHMENTS")], active_context=self.active_context())
        self.c.classroom.finalize_summary(ended.id, summary)
        sections = [("本节涉及", summary.topics), ("重点问题", summary.questions_asked),
                    ("未解决内容", summary.unresolved_points), ("下一步建议", summary.next_steps)]
        summary_text = "\n".join([summary.session_summary] + [f"{label}：{'、'.join(items)}"
            for label, items in sections if items])
        return AIInteractionResponse(message=f"课堂已结束 · {ended.duration_minutes} min\n{summary_text}",
            entities=[Entity(type="class_summary", id=ended.id, title=ended.course_name, detail=summary_text)],
            ui_actions=[UIAction(type="VIEW_CLASS_SUMMARY", entity_id=ended.id),
                        UIAction(type="CLEAR_ATTACHMENTS")],
            active_context=self.active_context(), limitations=summary.limitations)

    def edit(self, request: EditRequest) -> AIInteractionResponse:
        item = self.proposals.peek(request.proposal_id)
        fields = request.model_fields_set - {"proposal_id"}
        if item.kind == "problem":
            if not fields <= {"question", "chapter", "difficulty"}:
                raise ValidationError("题目提案只允许编辑题面、章节和难度。")
            data = dict(item.data)
            draft_data = dict(data["draft"])
            for field in fields:
                draft_data[field] = getattr(request, field)
            try:
                draft = ProblemDraft.model_validate(draft_data)
            except PydanticValidationError as error:
                raise ValidationError("题目提案字段无效。") from error
            course = self.c.courses.get_course(data["course_id"])
            if course is None:
                raise ValidationError("课程不存在。")
            self.proposals.take(request.proposal_id)
            data["draft"] = draft.model_dump()
            point = self.c.points.get_knowledge_point(draft.knowledge_point_id) if draft.knowledge_point_id else None
            return self._proposal("problem", data, "保存题目", {"课程": course.name,
                "题目": draft.question, "章节": draft.chapter, "知识点": point.name if point else None,
                "难度": draft.difficulty, "答案": draft.answer},
                ActiveContext(course_id=course.id, course_name=course.name))
        if item.kind == "mistake":
            if not fields <= {"mistake_type", "mistake_reason"}:
                raise ValidationError("错题提案只允许编辑错误类型和原因。")
            data = dict(item.data)
            draft_data = dict(data["draft"])
            for field in fields:
                draft_data[field] = getattr(request, field)
            draft = MistakeDraft.model_validate(draft_data)
            problem = self.c.problems.get_problem(data["problem_id"])
            if problem is None:
                raise ValidationError("题目不存在。")
            self.proposals.take(request.proposal_id)
            data["draft"] = draft.model_dump()
            return self._proposal("mistake", data, "保存错题", {"题目": problem.question[:160],
                "错误类型": draft.mistake_type, "可能原因": draft.mistake_reason},
                ActiveContext(course_id=problem.course_id, course_name=problem.course.name))
        raise ValidationError("该提案不可编辑。")
