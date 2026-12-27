"""与 AI Provider 无关的 Android 交互契约。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ImageInput(BaseModel):
    filename: str
    content_type: str
    data_base64: str


class InteractionRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    images: list[ImageInput] = Field(default_factory=list, max_length=4)
    active_course_id: int | None = None
    active_entity: dict[str, int] | None = None
    conversation_context: list[dict[str, str]] = Field(default_factory=list, max_length=20)


class UIAction(BaseModel):
    type: Literal["OPEN_PROBLEM", "OPEN_MISTAKE", "OPEN_COURSE", "CONFIRM_PROPOSAL", "CLEAR_ATTACHMENTS", "VIEW_CLASS_SUMMARY"]
    entity_id: int | None = None


class Entity(BaseModel):
    type: Literal["problem", "mistake", "course", "class_summary"]
    id: int
    title: str
    detail: str | None = None


class Confirmation(BaseModel):
    proposal_id: str
    type: Literal["problem", "mistake", "end_classroom"]
    title: str
    preview: dict[str, str | int | None]


class ActiveContext(BaseModel):
    course_id: int | None = None
    course_name: str | None = None
    classroom_id: int | None = None
    classroom_minutes: int | None = None


class AIInteractionResponse(BaseModel):
    message: str
    ui_actions: list[UIAction] = Field(default_factory=list)
    entities: list[Entity] = Field(default_factory=list)
    confirmation: Confirmation | None = None
    active_context: ActiveContext = Field(default_factory=ActiveContext)
    limitations: list[str] = Field(default_factory=list)
    summary_retry_session_id: int | None = None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    conversation_id: int | None = None


class EditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposal_id: str
    question: str | None = None
    chapter: str | None = None
    difficulty: int | None = None
    mistake_type: str | None = None
    mistake_reason: str | None = None


class ConversationTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: int | None = None
    client_message_id: str = Field(min_length=1, max_length=100)
    text: str = Field(default="", max_length=4000)
    images: list[ImageInput] = Field(default_factory=list, max_length=4)
    course_id: int | None = None
    active_entity: dict[str, int] | None = None


class ConversationCourseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course_id: int | None = None


class ConversationInsightStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["accepted", "dismissed"]
