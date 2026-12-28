"""完整对话、图片和整理候选的持久化操作。"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence

from PIL import Image
from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from studyos.core.exceptions import ValidationError
from studyos.database.models import (
    Conversation, ConversationInsight, ConversationMessage,
    ConversationMessageAttachment, Course, KnowledgePoint, Problem, utc_now,
)
from studyos.database.session import SessionLocal
from studyos.services.problem_attachment_service import FORMAT_INFO, ImageUpload, validate_image_upload
from studyos.storage.attachment_storage import AttachmentStorage


MESSAGE_PAGE_LIMIT = 30
RECENT_CONTEXT_LIMIT = 20
INSIGHT_TYPES = {
    "existing_knowledge_point", "possible_new_knowledge_point", "possible_problem",
    "possible_mistake", "memory_candidate", "open_question", "possible_confusion",
    "effective_explanation",
}


def conversation_title(text: str, image_count: int = 0) -> str:
    """根据首条用户文本生成可编辑的短标题，不额外调用模型。"""
    compact = re.sub(r"\s+", " ", text).strip(" 。！？?!.，, ")
    if not compact:
        return "图片讨论" if image_count else "新对话"
    return compact[:24] + ("…" if len(compact) > 24 else "")


def _dedupe_key(content: str) -> str:
    normalized = re.sub(r"\s+", "", content).casefold().strip("。！？?!.，,")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class ConversationService:
    """所有写入以 SQLite 为准，本地 Android 缓存只能辅助显示。"""

    def __init__(self, session_factory: Callable[[], Session] = SessionLocal,
                 storage: AttachmentStorage | None = None) -> None:
        self._session_factory = session_factory
        self.storage = storage or AttachmentStorage()

    @staticmethod
    def _require(session: Session, conversation_id: int) -> Conversation:
        item = session.get(Conversation, conversation_id)
        if item is None:
            raise ValidationError("对话不存在。")
        return item

    @staticmethod
    def _check_course(session: Session, course_id: int | None) -> None:
        if course_id is not None and session.get(Course, course_id) is None:
            raise ValidationError("课程不存在。")

    def get(self, conversation_id: int) -> Conversation:
        with self._session_factory() as session:
            return self._require(session, conversation_id)

    def list(self, *, query: str = "", course_id: int | None = None,
             limit: int | None = None) -> list[Conversation]:
        with self._session_factory() as session:
            statement = select(Conversation).order_by(
                Conversation.updated_at.desc(), Conversation.id.desc()
            )
            if limit is not None:
                statement = statement.limit(min(max(limit, 1), 100))
            if course_id is not None:
                statement = statement.where(Conversation.course_id == course_id)
            if query.strip():
                escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                statement = statement.where(or_(
                    Conversation.title.like(pattern, escape="\\"),
                    exists(select(ConversationMessage.id).where(
                        ConversationMessage.conversation_id == Conversation.id,
                        ConversationMessage.content.like(pattern, escape="\\"),
                    )),
                ))
            return list(session.scalars(statement).all())

    def messages(self, conversation_id: int, *, before_id: int | None = None,
                 limit: int = MESSAGE_PAGE_LIMIT) -> tuple[list[ConversationMessage], bool]:
        with self._session_factory() as session:
            self._require(session, conversation_id)
            count = min(max(limit, 1), 100)
            statement = select(ConversationMessage).options(
                selectinload(ConversationMessage.attachments)
            ).where(ConversationMessage.conversation_id == conversation_id)
            if before_id is not None:
                statement = statement.where(ConversationMessage.id < before_id)
            rows = list(session.scalars(statement.order_by(ConversationMessage.id.desc()).limit(count + 1)).all())
            return list(reversed(rows[:count])), len(rows) > count

    def recent_messages(self, conversation_id: int, limit: int = RECENT_CONTEXT_LIMIT
                        ) -> list[ConversationMessage]:
        rows, _ = self.messages(conversation_id, limit=limit)
        return rows

    def _validate_retry(self, existing: ConversationMessage, conversation_id: int | None,
                        text: str, requested_course: int | None,
                        images: Sequence[ImageUpload] | None) -> None:
        if existing.role != "user" or (conversation_id is not None and existing.conversation_id != conversation_id):
            raise ValidationError("消息标识已属于其他对话。")
        if existing.content != text.strip():
            raise ValidationError("消息标识与内容不一致。")

        # Only the current assignment is stored. An explicit conversation survives moves.
        if conversation_id is None and requested_course is not None and (
                existing.conversation.course_id != requested_course):
            raise ValidationError("消息标识与课程不一致。")

        # The relationship is ordered by attachment ID, independent of the active visual.
        originals = existing.attachments
        if images is not None and len(images) != len(originals):
            raise ValidationError("消息标识与图片不一致。")
        for index, original in enumerate(originals):
            try:
                path = self.storage.resolve(original.file_path)
                with path.open("rb") as stream:
                    if images is None:
                        if path.stat().st_size != original.file_size:
                            raise ValidationError("无法核对原图。")
                        # A retry without a new copy must not trust file length alone.
                        with Image.open(stream) as image:
                            if image.format not in FORMAT_INFO or FORMAT_INFO[image.format][1] != original.mime_type:
                                raise ValidationError("无法核对原图。")
                            image.verify()
                    else:
                        data = images[index].data
                        if original.file_size != len(data) or stream.read(len(data) + 1) != data:
                            raise ValidationError("消息标识与图片不一致。")
            except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
                raise ValidationError("无法核对原图。") from None

    def create_user_message(self, *, conversation_id: int | None, client_message_id: str,
                            text: str, uploads: Sequence[ImageUpload] | None,
                            course_id: int | None = None,
                            initial_course_id: int | None = None) -> tuple[Conversation, ConversationMessage]:
        """用户消息先独立提交；Provider 出错也不会丢失。"""
        if not client_message_id or len(client_message_id) > 100:
            raise ValidationError("消息标识无效。")
        if not text.strip() and not uploads:
            raise ValidationError("请输入问题或添加图片。")
        supplied_images = uploads
        uploads = uploads or ()
        if len(uploads) > 4:
            raise ValidationError("一次最多提供 4 张图片。")
        validated = [validate_image_upload(upload) for upload in uploads]
        written: list[str] = []
        try:
            with self._session_factory() as session:
                existing = session.scalar(select(ConversationMessage).where(
                    ConversationMessage.client_message_id == client_message_id
                ))
                if existing is not None:
                    self._validate_retry(existing, conversation_id, text, course_id, supplied_images)
                    return self._require(session, existing.conversation_id), existing

                if conversation_id is None:
                    # Active classroom and inference apply to creation, never to retry identity.
                    target = initial_course_id if initial_course_id is not None else course_id
                    self._check_course(session, target)
                    conversation = Conversation(
                        course_id=target, title=conversation_title(text, len(uploads))
                    )
                    session.add(conversation)
                    session.flush()
                else:
                    conversation = self._require(session, conversation_id)
                message = ConversationMessage(
                    conversation_id=conversation.id, role="user", content=text.strip(),
                    client_message_id=client_message_id,
                )
                session.add(message)
                session.flush()
                for upload, (extension, mime) in zip(uploads, validated):
                    path = self.storage.new_conversation_path(extension)
                    self.storage.write(path, upload.data)
                    written.append(path)
                    session.add(ConversationMessageAttachment(
                        message_id=message.id, file_path=path,
                        original_filename=upload.filename or "图片", mime_type=mime,
                        file_size=len(upload.data),
                    ))
                if uploads:
                    conversation.active_visual_message_id = message.id
                conversation.updated_at = utc_now()
                session.commit()
                return conversation, message
        except IntegrityError:
            for path in written:
                self.storage.delete(path)
            with self._session_factory() as session:
                existing = session.scalar(select(ConversationMessage).where(
                    ConversationMessage.client_message_id == client_message_id
                ))
                if existing is None:
                    raise ValidationError("消息标识冲突。")
                self._validate_retry(existing, conversation_id, text, course_id, supplied_images)
                return self._require(session, existing.conversation_id), existing
        except Exception:
            for path in written:
                self.storage.delete(path)
            raise

    def assistant_for(self, user_message_id: int) -> ConversationMessage | None:
        with self._session_factory() as session:
            return session.scalar(select(ConversationMessage).where(
                ConversationMessage.reply_to_message_id == user_message_id
            ))

    def save_assistant(self, conversation_id: int, user_message_id: int,
                       content: str) -> ConversationMessage:
        with self._session_factory() as session:
            conversation = self._require(session, conversation_id)
            user = session.get(ConversationMessage, user_message_id)
            if user is None or user.role != "user" or user.conversation_id != conversation_id:
                raise ValidationError("待回复消息不存在。")
            existing = session.scalar(select(ConversationMessage).where(
                ConversationMessage.reply_to_message_id == user_message_id
            ))
            if existing is not None:
                return existing
            assistant = ConversationMessage(
                conversation_id=conversation_id, role="assistant", content=content,
                reply_to_message_id=user_message_id,
            )
            session.add(assistant)
            conversation.updated_at = utc_now()
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                found = session.scalar(select(ConversationMessage).where(
                    ConversationMessage.reply_to_message_id == user_message_id
                ))
                if found is None:
                    raise
                return found
            return assistant

    def append_assistant_event(self, conversation_id: int, content: str) -> ConversationMessage:
        """保存用户已确认提案或课堂总结后的可见结果。"""
        with self._session_factory() as session:
            conversation = self._require(session, conversation_id)
            message = ConversationMessage(
                conversation_id=conversation_id, role="assistant", content=content,
            )
            session.add(message)
            conversation.updated_at = utc_now()
            session.commit()
            return message

    def update_course(self, conversation_id: int, course_id: int | None) -> Conversation:
        with self._session_factory() as session:
            self._check_course(session, course_id)
            item = self._require(session, conversation_id)
            item.course_id = course_id
            item.updated_at = utc_now()
            session.commit()
            return item

    def stop_visual(self, conversation_id: int) -> Conversation:
        with self._session_factory() as session:
            item = self._require(session, conversation_id)
            item.active_visual_message_id = None
            item.updated_at = utc_now()
            session.commit()
            return item

    def active_images(self, conversation_id: int) -> list[tuple[ConversationMessageAttachment, bytes]]:
        with self._session_factory() as session:
            item = self._require(session, conversation_id)
            if item.active_visual_message_id is None:
                return []
            message = session.get(ConversationMessage, item.active_visual_message_id)
            if message is None or message.conversation_id != conversation_id or message.role != "user":
                return []
            attachments = list(session.scalars(select(ConversationMessageAttachment).where(
                ConversationMessageAttachment.message_id == message.id
            ).order_by(ConversationMessageAttachment.id)).all())
            return [(attachment, self.storage.resolve(attachment.file_path).read_bytes())
                    for attachment in attachments]

    def attachment(self, attachment_id: int) -> tuple[ConversationMessageAttachment, bytes]:
        with self._session_factory() as session:
            attachment = session.get(ConversationMessageAttachment, attachment_id)
            if attachment is None:
                raise ValidationError("图片不存在。")
            return attachment, self.storage.resolve(attachment.file_path).read_bytes()

    def summary_batch(self, conversation_id: int, recent_limit: int = RECENT_CONTEXT_LIMIT,
                      threshold: int = 12, batch_limit: int = 30
                      ) -> tuple[Conversation, list[ConversationMessage]]:
        """只返回尚未压缩且位于最近窗口之外的一小段原文。"""
        with self._session_factory() as session:
            item = self._require(session, conversation_id)
            recent_ids = list(session.scalars(select(ConversationMessage.id).where(
                ConversationMessage.conversation_id == conversation_id
            ).order_by(ConversationMessage.id.desc()).limit(recent_limit)).all())
            if not recent_ids:
                return item, []
            statement = select(ConversationMessage).where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.id < min(recent_ids),
            )
            if item.summary_upto_message_id is not None:
                statement = statement.where(ConversationMessage.id > item.summary_upto_message_id)
            rows = list(session.scalars(statement.order_by(ConversationMessage.id).limit(batch_limit)).all())
            return item, rows if len(rows) >= threshold else []

    def save_summary(self, conversation_id: int, cutoff_id: int, summary: str) -> Conversation:
        with self._session_factory() as session:
            item = self._require(session, conversation_id)
            cutoff = session.get(ConversationMessage, cutoff_id)
            if cutoff is None or cutoff.conversation_id != conversation_id:
                raise ValidationError("摘要边界无效。")
            if item.summary_upto_message_id is not None and cutoff_id <= item.summary_upto_message_id:
                return item
            item.summary = summary[:6000]
            item.summary_upto_message_id = cutoff_id
            session.commit()
            return item

    def reset_summary(self, conversation_id: int) -> Conversation:
        """丢弃派生摘要，下次满足阈值时从原始消息重新压缩。"""
        with self._session_factory() as session:
            item = self._require(session, conversation_id)
            item.summary = None
            item.summary_upto_message_id = None
            session.commit()
            return item

    def add_insight(self, *, conversation_id: int, insight_type: str, content: str,
                    evidence_message_ids: list[int], source: str,
                    target_id: int | None = None) -> ConversationInsight | None:
        """只接受本对话证据及同课程知识点，重复建议保持原状态。"""
        if insight_type not in INSIGHT_TYPES or source not in {"explicit_user_statement", "model_inference"}:
            return None
        content = content.strip()[:1000]
        if not content or not evidence_message_ids:
            return None
        with self._session_factory() as session:
            conversation = self._require(session, conversation_id)
            valid_ids = set(session.scalars(select(ConversationMessage.id).where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.id.in_(evidence_message_ids),
            )).all())
            if valid_ids != set(evidence_message_ids):
                return None
            if target_id is not None:
                if insight_type == "existing_knowledge_point":
                    target = session.get(KnowledgePoint, target_id)
                elif insight_type == "possible_mistake":
                    target = session.get(Problem, target_id)
                else:
                    return None
                if target is None or target.course_id != conversation.course_id:
                    return None
            key = _dedupe_key(content)
            existing = session.scalar(select(ConversationInsight).where(
                ConversationInsight.conversation_id == conversation_id,
                ConversationInsight.insight_type == insight_type,
                ConversationInsight.dedupe_key == key,
            ))
            if existing is not None:
                return existing
            item = ConversationInsight(
                conversation_id=conversation_id, insight_type=insight_type,
                target_id=target_id, content=content, status="suggested", source=source,
                evidence_message_ids=sorted(valid_ids), dedupe_key=key,
            )
            session.add(item)
            session.commit()
            return item

    def insights(self, conversation_id: int) -> list[ConversationInsight]:
        with self._session_factory() as session:
            self._require(session, conversation_id)
            return list(session.scalars(select(ConversationInsight).where(
                ConversationInsight.conversation_id == conversation_id
            ).order_by(ConversationInsight.id.desc())).all())

    def get_insight(self, conversation_id: int, insight_id: int) -> ConversationInsight:
        with self._session_factory() as session:
            self._require(session, conversation_id)
            item = session.get(ConversationInsight, insight_id)
            if item is None or item.conversation_id != conversation_id:
                raise ValidationError("候选不存在。")
            return item

    def mark_insight_accepted(self, conversation_id: int, insight_id: int,
                              target_id: int | None) -> ConversationInsight:
        """正式 Service 完成确认写入后，再记录候选接受状态。"""
        with self._session_factory() as session:
            self._require(session, conversation_id)
            item = session.get(ConversationInsight, insight_id)
            if item is None or item.conversation_id != conversation_id:
                raise ValidationError("候选不存在。")
            if item.status == "accepted":
                return item
            if item.status != "suggested":
                raise ValidationError("候选已处理。")
            item.target_id = target_id
            item.status = "accepted"
            item.updated_at = utc_now()
            session.commit()
            return item

    def set_insight_status(self, conversation_id: int, insight_id: int,
                           status: str) -> ConversationInsight:
        """状态操作只处理候选；正式学习写入仍使用现有 Service/提案。"""
        if status not in {"accepted", "dismissed"}:
            raise ValidationError("候选状态无效。")
        with self._session_factory() as session:
            self._require(session, conversation_id)
            item = session.get(ConversationInsight, insight_id)
            if item is None or item.conversation_id != conversation_id:
                raise ValidationError("候选不存在。")
            if item.status != "suggested" and item.status != status:
                raise ValidationError("候选已处理。")
            if status == "accepted" and item.insight_type != "existing_knowledge_point":
                raise ValidationError("请通过现有学习提案确认正式写入。")
            item.status = status
            item.updated_at = utc_now()
            session.commit()
            return item
