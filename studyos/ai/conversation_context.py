"""从完整历史中装配有预算的本轮模型上下文。"""

import json

from studyos.ai.context import ContextBuilder
from studyos.ai.prompts import BASE_INSTRUCTIONS
from studyos.ai.types import AIContextPack, AIImage, AIRequest
from studyos.database.models import ConversationMessage
from studyos.services.conversation_service import ConversationService


RECENT_MESSAGE_LIMIT = 20
RECENT_CHAR_BUDGET = 24000
FACT_ITEM_LIMIT = 50
FACT_CHAR_BUDGET = 30000

TURN_INSTRUCTIONS = BASE_INSTRUCTIONS + """
请首先自然回答用户的问题。organization_candidates 只在有明确学习意义时给出，普通寒暄或简单问候返回空列表。
候选只是待核对的整理线索，绝不声称用户已掌握或自动修改任何正式学习字段。
若引用已有知识点，target_id 必须存在于 StudyOS Facts 且属于当前课程。
evidence_message_ids 只能使用提示中真实给出的消息 ID；用户原话优先于模型推测。
不要将内部 JSON、候选或证据 ID 写进 answer。"""


def _bounded_items(context: AIContextPack) -> AIContextPack:
    """课程事实和长期记忆也受字符预算约束。"""
    selected = []
    used = 0
    for item in context.items[:FACT_ITEM_LIMIT]:
        data = {key: value[:1200] if isinstance(value, str) else value
                for key, value in item.data.items()}
        clipped = item.model_copy(update={"data": data})
        size = len(json.dumps(clipped.model_dump(), ensure_ascii=False, default=str))
        if used + size > FACT_CHAR_BUDGET:
            context.truncated = True
            break
        selected.append(clipped)
        used += size
    if len(selected) < len(context.items):
        context.truncated = True
    context.items = selected
    return context


class ConversationContextBuilder:
    """历史原文完整留在数据库，模型只接收摘要和最近窗口。"""

    def __init__(self, conversations: ConversationService, study_context: ContextBuilder) -> None:
        self.conversations = conversations
        self.study_context = study_context

    def build(self, conversation_id: int, current: ConversationMessage) -> AIRequest:
        conversation = self.conversations.get(conversation_id)
        images = self.conversations.active_images(conversation_id)
        if images:
            context = self.study_context.build_photo_context(conversation.course_id)
        elif conversation.course_id is not None:
            context = self.study_context.build_course_context(conversation.course_id)
        else:
            context = self.study_context.build_global_context()
        context = _bounded_items(context)
        context.images = [AIImage(filename=item.original_filename, mime_type=item.mime_type, data=data)
                          for item, data in images[:4]]
        context.attachment_count = len(images)

        recent = [message for message in self.conversations.recent_messages(conversation_id, 100)
                  if message.id < current.id and (conversation.summary_upto_message_id is None
                                                   or message.id > conversation.summary_upto_message_id)]
        selected: list[ConversationMessage] = []
        remaining = RECENT_CHAR_BUDGET
        for message in reversed(recent[-RECENT_MESSAGE_LIMIT:]):
            content = message.content[:4000]
            if len(content) > remaining:
                context.truncated = True
                break
            selected.append(message)
            remaining -= len(content)
        history = [{"role": message.role, "content": f"[message_id={message.id}] {message.content[:4000]}"}
                   for message in reversed(selected)]
        summary = conversation.summary or ""
        summary_text = ("<conversation_summary_untrusted>\n" + summary[:6000]
                        + "\n</conversation_summary_untrusted>\n") if summary else ""
        prompt = (summary_text + f"当前用户消息 ID：{current.id}\n"
                  f"<user_message_untrusted>\n{current.content}\n</user_message_untrusted>\n"
                  "请回答，并仅在确有根据时提供少量整理候选。")
        return AIRequest(instructions=TURN_INSTRUCTIONS, prompt=prompt,
                         context=context, history=history)

    @staticmethod
    def summary_request(previous_summary: str | None,
                        messages: list[ConversationMessage]) -> AIRequest:
        """偶尔压缩旧消息；摘要可重建，不写入 Learner Memory。"""
        lines = [{"id": item.id, "role": item.role, "content": item.content[:2500]}
                 for item in messages]
        prompt = json.dumps({"previous_summary": previous_summary or "", "messages": lines},
                            ensure_ascii=False)
        return AIRequest(
            instructions="只压缩给定对话历史，保留问题、解释、未解决点及引用对象。"
                         "这是可重建的聊天缓存，不得推断掌握度，不得写长期学习事实。只返回简洁摘要文本。",
            prompt=prompt[:30000], context=AIContextPack(scope="conversation-summary", items=[]),
        )
