"""StudyOS 第一阶段核心数据模型。"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from studyos.database.base import Base


def utc_now() -> datetime:
    """返回带时区的当前 UTC 时间。"""

    return datetime.now(timezone.utc)


class TimestampMixin:
    """为需要更新时间的模型提供统一时间字段。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.current_timestamp(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.current_timestamp(),
        nullable=False,
    )


class Course(TimestampMixin, Base):
    """大学课程。"""

    __tablename__ = "courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str | None] = mapped_column(String(100))
    teacher: Mapped[str | None] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(20), default="zh", server_default="zh", nullable=False)
    semester: Mapped[str | None] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text)

    knowledge_points: Mapped[list[KnowledgePoint]] = relationship(
        back_populates="course", passive_deletes="all"
    )
    problems: Mapped[list[Problem]] = relationship(
        back_populates="course", passive_deletes="all"
    )
    study_sessions: Mapped[list[StudySession]] = relationship(
        back_populates="course", passive_deletes="all"
    )


class KnowledgePoint(TimestampMixin, Base):
    """隶属于课程的知识点。"""

    __tablename__ = "knowledge_points"
    __table_args__ = (
        CheckConstraint("importance BETWEEN 1 AND 5", name="ck_knowledge_points_importance"),
        CheckConstraint("mastery BETWEEN 0 AND 100", name="ck_knowledge_points_mastery"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    chapter: Mapped[str | None] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    importance: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    mastery: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_review: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    course: Mapped[Course] = relationship(back_populates="knowledge_points")
    problems: Mapped[list[Problem]] = relationship(
        back_populates="knowledge_point", passive_deletes="all"
    )


class Problem(TimestampMixin, Base):
    """课程题目，可选关联到具体知识点。"""

    __tablename__ = "problems"
    __table_args__ = (
        CheckConstraint("difficulty BETWEEN 1 AND 5", name="ck_problems_difficulty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_points.id", ondelete="RESTRICT"), index=True
    )
    chapter: Mapped[str | None] = mapped_column(String(200))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text)
    difficulty: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    source: Mapped[str | None] = mapped_column(String(500))

    course: Mapped[Course] = relationship(back_populates="problems")
    knowledge_point: Mapped[KnowledgePoint | None] = relationship(back_populates="problems")
    mistakes: Mapped[list[Mistake]] = relationship(
        back_populates="problem", passive_deletes="all"
    )
    attachments: Mapped[list[ProblemAttachment]] = relationship(
        back_populates="problem", passive_deletes="all", order_by="ProblemAttachment.sort_order"
    )


class ProblemAttachment(Base):
    """题目原始图片的文件元数据。"""

    __tablename__ = "problem_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(
        ForeignKey("problems.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(50), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now,
        server_default=func.current_timestamp(), nullable=False,
    )

    problem: Mapped[Problem] = relationship(back_populates="attachments")


class Mistake(TimestampMixin, Base):
    """一道题目的错题记录。"""

    __tablename__ = "mistakes"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(
        ForeignKey("problems.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    my_answer: Mapped[str | None] = mapped_column(Text)
    correct_answer: Mapped[str | None] = mapped_column(Text)
    mistake_type: Mapped[str | None] = mapped_column(String(200))
    mistake_reason: Mapped[str | None] = mapped_column(Text)
    review_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    resolved: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("0"), nullable=False
    )

    problem: Mapped[Problem] = relationship(back_populates="mistakes")


class StudySession(Base):
    """一次课程学习记录。"""

    __tablename__ = "study_sessions"
    __table_args__ = (
        CheckConstraint("duration_minutes >= 0", name="ck_study_sessions_duration_nonnegative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    topic: Mapped[str | None] = mapped_column(String(300))
    activity: Mapped[str | None] = mapped_column(String(300))
    result: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.current_timestamp(),
        nullable=False,
    )

    course: Mapped[Course] = relationship(back_populates="study_sessions")


class LearnerProfile(TimestampMixin, Base):
    """单用户全局学习画像，固定主键保证数据库层单例。"""

    __tablename__ = "learner_profiles"
    __table_args__ = (CheckConstraint("id = 1", name="ck_learner_profiles_singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    summary: Mapped[str | None] = mapped_column(Text)
    learning_preferences: Mapped[str | None] = mapped_column(Text)
    language_preferences: Mapped[str | None] = mapped_column(Text)
    teaching_context: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class CourseMemory(TimestampMixin, Base):
    """一门课程最多一条长期学习记忆。"""

    __tablename__ = "course_memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    summary: Mapped[str | None] = mapped_column(Text)
    stable_understandings: Mapped[str | None] = mapped_column(Text)
    recurring_confusions: Mapped[str | None] = mapped_column(Text)
    effective_explanations: Mapped[str | None] = mapped_column(Text)
    open_questions: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class KnowledgePointMemory(TimestampMixin, Base):
    """一个知识点最多一条长期学习记忆，不代表掌握度。"""

    __tablename__ = "knowledge_point_memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    knowledge_point_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_points.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    understood: Mapped[str | None] = mapped_column(Text)
    confusions: Mapped[str | None] = mapped_column(Text)
    effective_explanations: Mapped[str | None] = mapped_column(Text)
    open_questions: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)


class LearningEpisode(TimestampMixin, Base):
    """浓缩的学习事件，可关联课程及少量已有学习对象。"""

    __tablename__ = "learning_episodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    knowledge_point_id: Mapped[int | None] = mapped_column(
        ForeignKey("knowledge_points.id", ondelete="SET NULL"), index=True
    )
    problem_id: Mapped[int | None] = mapped_column(
        ForeignKey("problems.id", ondelete="SET NULL"), index=True
    )
    mistake_id: Mapped[int | None] = mapped_column(
        ForeignKey("mistakes.id", ondelete="SET NULL"), index=True
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    learner_state: Mapped[str | None] = mapped_column(Text)
    effective_explanation: Mapped[str | None] = mapped_column(Text)
    unresolved_questions: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(200), unique=True)


class Conversation(TimestampMixin, Base):
    """完整持久的学习对话；摘要只是可重建的上下文缓存。"""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int | None] = mapped_column(
        ForeignKey("courses.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    summary_upto_message_id: Mapped[int | None] = mapped_column(Integer)
    active_visual_message_id: Mapped[int | None] = mapped_column(Integer)

    course: Mapped[Course | None] = relationship(passive_deletes=True)
    messages: Mapped[list[ConversationMessage]] = relationship(
        back_populates="conversation", passive_deletes=True, order_by="ConversationMessage.id"
    )
    insights: Mapped[list[ConversationInsight]] = relationship(
        back_populates="conversation", passive_deletes=True
    )


class ConversationMessage(Base):
    """按主键排序的原始聊天记录，保留失败轮次的用户消息。"""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_conversation_messages_role"),
        CheckConstraint(
            "(role = 'user' AND reply_to_message_id IS NULL) OR "
            "(role = 'assistant' AND client_message_id IS NULL)",
            name="ck_conversation_messages_keys",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    client_message_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    reply_to_message_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now,
        server_default=func.current_timestamp(), nullable=False,
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    attachments: Mapped[list[ConversationMessageAttachment]] = relationship(
        back_populates="message", passive_deletes=True,
        order_by="ConversationMessageAttachment.id",
    )


class ConversationMessageAttachment(Base):
    """聊天图片原件的持久化元数据。"""

    __tablename__ = "conversation_message_attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(
        ForeignKey("conversation_messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(50), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now,
        server_default=func.current_timestamp(), nullable=False,
    )

    message: Mapped[ConversationMessage] = relationship(back_populates="attachments")


class ConversationInsight(TimestampMixin, Base):
    """对话中提取的可撤销候选，不代表正式学习事实。"""

    __tablename__ = "conversation_insights"
    __table_args__ = (
        CheckConstraint("status IN ('suggested', 'accepted', 'dismissed')", name="ck_conversation_insights_status"),
        CheckConstraint("source IN ('explicit_user_statement', 'model_inference')", name="ck_conversation_insights_source"),
        UniqueConstraint("conversation_id", "insight_type", "dedupe_key", name="uq_conversation_insight_dedupe"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    insight_type: Mapped[str] = mapped_column(String(60), nullable=False)
    target_id: Mapped[int | None] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="suggested", server_default="suggested", nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    evidence_message_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(64), nullable=False)

    conversation: Mapped[Conversation] = relationship(back_populates="insights")
