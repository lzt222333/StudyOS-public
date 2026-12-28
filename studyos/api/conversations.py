"""正式对话回合：先保存用户输入，再生成回答和可验证候选。"""

import base64
import logging
import re
import threading

from studyos.ai.conversation_context import ConversationContextBuilder
from studyos.ai.provider import AIError, AIStructuredOutputError
from studyos.ai.types import ConversationTurnResult
from studyos.api.application import StudyOSApplication, decode_images
from studyos.api.contracts import (
    AIInteractionResponse, ActiveContext, ConversationTurnRequest, ImageInput,
    InteractionRequest,
)
from studyos.core.exceptions import ValidationError
from studyos.services.conversation_service import ConversationService


LOGGER = logging.getLogger(__name__)
SPECIAL_INTENT = re.compile(
    r"下课了|结束.{0,4}课堂|下课吧|开始.{0,20}课堂|上课了|"
    r"(把|帮我).{0,10}(题|这道).{0,10}(记|存)|保存.{0,4}题|"
    r"(这|此).{0,4}题.{0,8}(错|做错)|我的错题|记录.{0,4}错误"
)


class ConversationApplication:
    """用数据库消息作为唯一历史来源，保留现有学习提案流程。"""

    def __init__(self, legacy: StudyOSApplication, conversations: ConversationService) -> None:
        self.legacy = legacy
        self.conversations = conversations
        self.context = ConversationContextBuilder(conversations, legacy.c.context)
        self._turn_lock = threading.Lock()

    def _new_course_id(self, text: str, explicit_id: int | None) -> int | None:
        active = self.legacy.active_context()
        if active.course_id is not None:
            return active.course_id
        if explicit_id is not None:
            if self.legacy.c.courses.get_course(explicit_id) is None:
                raise ValidationError("课程不存在。")
            return explicit_id
        inferred = self.legacy._course(text, None, ActiveContext())
        return inferred.id if inferred is not None else None

    def _response(self, conversation_id: int, user_id: int, assistant_id: int,
                  response: AIInteractionResponse) -> dict:
        conversation = self.conversations.get(conversation_id)
        data = response.model_dump()
        data.update({
            "conversation_id": conversation_id,
            "user_message_id": user_id,
            "assistant_message_id": assistant_id,
            "course_id": conversation.course_id,
            "title": conversation.title,
            "active_visual_message_id": conversation.active_visual_message_id,
        })
        return data

    def _compact(self, conversation_id: int) -> None:
        if self.legacy.provider is None:
            return
        conversation, batch = self.conversations.summary_batch(conversation_id)
        if not batch:
            return
        try:
            request = self.context.summary_request(conversation.summary, batch)
            result = self.legacy.provider.generate_text(request)
            if result.text.strip():
                self.conversations.save_summary(conversation_id, batch[-1].id, result.text.strip())
        except Exception:
            LOGGER.warning("对话摘要更新失败，继续使用已有上下文", exc_info=True)

    def _special(self, request: ConversationTurnRequest, conversation_id: int,
                 current_user_id: int) -> AIInteractionResponse:
        history = [{"role": item.role, "content": item.content}
                   for item in self.conversations.recent_messages(conversation_id, 20)
                   if item.id < current_user_id]
        images = request.images
        if not images:
            images = [ImageInput(filename=item.original_filename, content_type=item.mime_type,
                                 data_base64=base64.b64encode(data).decode("ascii"))
                      for item, data in self.conversations.active_images(conversation_id)]
        conversation = self.conversations.get(conversation_id)
        return self.legacy.interact(InteractionRequest(
            text=request.text or "请看这张图片。", images=images,
            active_course_id=conversation.course_id,
            active_entity=request.active_entity,
            conversation_context=history,
        ))

    def send(self, request: ConversationTurnRequest) -> dict:
        """进程内串行化轮次；数据库唯一约束处理跨进程重试。"""
        with self._turn_lock:
            uploads = decode_images(request.images)
            course_id = (self._new_course_id(request.text, request.course_id)
                         if request.conversation_id is None else None)
            conversation, user = self.conversations.create_user_message(
                conversation_id=request.conversation_id,
                client_message_id=request.client_message_id,
                text=request.text or "请帮我看看这张图片。",
                uploads=uploads if "images" in request.model_fields_set else None,
                course_id=request.course_id, initial_course_id=course_id,
            )
            existing = self.conversations.assistant_for(user.id)
            if existing is not None:
                return self._response(conversation.id, user.id, existing.id,
                                      AIInteractionResponse(message=existing.content,
                                                            active_context=self.legacy.active_context()))
            if conversation.course_id is None:
                inferred = self._new_course_id(request.text, request.course_id)
                if inferred is not None:
                    conversation = self.conversations.update_course(conversation.id, inferred)
            self._compact(conversation.id)
            if SPECIAL_INTENT.search(request.text):
                result = self._special(request, conversation.id, user.id)
                answer = result.message
                candidates = []
            else:
                if self.legacy.provider is None:
                    raise ValidationError("AI 尚未配置。")
                model_request = self.context.build(conversation.id, user)
                try:
                    turn = self.legacy.provider.generate_structured(model_request, ConversationTurnResult)
                    answer = turn.answer
                    candidates = turn.organization_candidates[:3]
                    limitations = turn.limitations
                except AIStructuredOutputError:
                    # 整理结果损坏时仍尽力取得正常答案。
                    fallback = self.legacy.provider.generate_text(model_request)
                    answer = fallback.text
                    candidates = []
                    limitations = []
                result = AIInteractionResponse(
                    message=answer, active_context=self.legacy.active_context(),
                    limitations=limitations,
                )
                if model_request.context.truncated:
                    result.limitations.append("本轮上下文已按预算截断。")
            assistant = self.conversations.save_assistant(conversation.id, user.id, answer)
            active = self.legacy.active_context()
            if active.classroom_id is not None and not SPECIAL_INTENT.search(request.text):
                try:
                    self.legacy.c.classroom.record_ai_exchange(
                        active.course_id, user.content, answer,
                        len(self.conversations.active_images(conversation.id)),
                    )
                except Exception:
                    LOGGER.warning("课堂活动记录失败，对话回答已保存", exc_info=True)
            for candidate in candidates:
                try:
                    self.conversations.add_insight(
                        conversation_id=conversation.id,
                        insight_type=candidate.insight_type,
                        content=candidate.content,
                        evidence_message_ids=candidate.evidence_message_ids or [user.id],
                        source=candidate.source,
                        target_id=candidate.target_id,
                    )
                except Exception:
                    LOGGER.warning("对话整理候选保存失败，回答已保存", exc_info=True)
            return self._response(conversation.id, user.id, assistant.id, result)

    def update_insight_status(self, conversation_id: int, insight_id: int,
                              status: str) -> dict:
        """只有此显式接口可通过现有 Service 写入正式学习数据。"""
        if status == "dismissed":
            item = self.conversations.set_insight_status(conversation_id, insight_id, status)
            return {"id": item.id, "status": item.status, "target_id": item.target_id}
        if status != "accepted":
            raise ValidationError("候选状态无效。")
        with self._turn_lock:
            item = self.conversations.get_insight(conversation_id, insight_id)
            if item.status == "accepted":
                return {"id": item.id, "status": item.status, "target_id": item.target_id}
            if item.status != "suggested":
                raise ValidationError("候选已处理。")
            conversation = self.conversations.get(conversation_id)
            course_id = conversation.course_id
            if course_id is None:
                raise ValidationError("请先为对话选择课程。")
            target_id = item.target_id
            if item.insight_type == "existing_knowledge_point":
                point = self.legacy.c.points.get_knowledge_point(target_id)
                if point is None or point.course_id != course_id:
                    raise ValidationError("知识点已不存在或不属于当前课程。")
            elif item.insight_type == "possible_new_knowledge_point":
                matching = next((point for point in self.legacy.c.points.list_knowledge_points(
                    course_id=course_id) if point.name == item.content), None)
                target_id = (matching or self.legacy.c.points.create_knowledge_point(
                    course_id, item.content)).id
            elif item.insight_type == "possible_problem":
                matching = next((problem for problem in self.legacy.c.problems.list_problems(
                    course_id=course_id, search=item.content)
                    if problem.question == item.content), None)
                target_id = (matching or self.legacy.c.problems.create_problem(
                    course_id, item.content, source=f"conversation_insight:{item.id}")).id
            elif item.insight_type == "possible_mistake":
                problem = self.legacy.c.problems.get_problem(target_id) if target_id else None
                if problem is None or problem.course_id != course_id:
                    raise ValidationError("请先通过题目提案保存并关联这道题。")
                matching = next((mistake for mistake in self.legacy.c.mistakes.list_mistakes(
                    problem_id=problem.id) if mistake.mistake_reason == item.content), None)
                target_id = (matching or self.legacy.c.mistakes.create_mistake(
                    problem.id, mistake_reason=item.content)).id
            else:
                field = {
                    "memory_candidate": "notes", "open_question": "open_questions",
                    "possible_confusion": "recurring_confusions",
                    "effective_explanation": "effective_explanations",
                }.get(item.insight_type)
                if field is None:
                    raise ValidationError("不支持接受这种候选。")
                memory = self.legacy.c.memory.get_course_memory(course_id)
                original = getattr(memory, field) if memory else None
                lines = original.splitlines() if original else []
                updated = original if item.content in lines else "\n".join([*lines, item.content])
                target_id = self.legacy.c.memory.upsert_course_memory(
                    course_id, **{field: updated}).id
            accepted = self.conversations.mark_insight_accepted(
                conversation_id, insight_id, target_id)
            return {"id": accepted.id, "status": accepted.status,
                    "target_id": accepted.target_id}
