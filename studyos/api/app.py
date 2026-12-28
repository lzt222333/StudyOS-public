"""Android API：认证、请求校验和序列化；业务由应用层负责。"""

import hmac
import io
import logging
import os
from collections.abc import Callable

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from studyos.ai.factory import create_provider
from studyos.ai.provider import AIError, friendly_ai_error
from studyos.api.application import StudyOSApplication, StudyOSCapabilities, decode_images
from studyos.api.conversations import ConversationApplication
from studyos.api.contracts import (ConfirmRequest, ConversationCourseRequest,
                                   ConversationInsightStatusRequest, ConversationTurnRequest,
                                   EditRequest, ImageInput, InteractionRequest)
from studyos.core.exceptions import StudyOSError
from studyos.database.session import SessionLocal

LOGGER = logging.getLogger(__name__)


# Pydantic locations can contain arbitrary extra fields and dictionary keys.
_PUBLIC_FIELDS = {"body", "path", "query", "header", "limit", "before_id",
                  "attachment_id", "insight_id", "session_id", "problem_id", "mistake_id"}
for _schema in (ConfirmRequest, ConversationCourseRequest, ConversationInsightStatusRequest,
                ConversationTurnRequest, EditRequest, ImageInput, InteractionRequest):
    _PUBLIC_FIELDS.update(_schema.model_fields)

_VALIDATION_HINTS = {
    "json_invalid": "JSON 格式无效。",
    "missing": "缺少必填字段。",
    "extra_forbidden": "包含不支持的字段。",
    "int_parsing": "请填写整数。",
    "int_type": "请填写整数。",
    "string_type": "请填写文本。",
    "string_too_long": "文本过长。",
    "string_too_short": "文本过短。",
    "too_long": "项目数量超过限制。",
}


def _safe_validation_detail(error: dict) -> dict:
    location = [part if isinstance(part, int) or part in _PUBLIC_FIELDS else "field"
                for part in error["loc"]]
    kind = error["type"]
    return {"loc": location, "type": kind, "msg": _VALIDATION_HINTS.get(kind, "字段值或格式无效。")}


def create_app(*, session_factory: Callable[[], Session] = SessionLocal,
               provider=None, token: str | None = None, capabilities=None) -> FastAPI:
    access_token = token if token is not None else os.environ.get("STUDYOS_API_TOKEN", "")
    if len(access_token) < 32:
        raise RuntimeError("请先配置至少 32 字符的 STUDYOS_API_TOKEN。")
    app = FastAPI(title="StudyOS API", version="0.1", docs_url=None, redoc_url=None,
                  openapi_url=None)
    application = StudyOSApplication(capabilities or StudyOSCapabilities(session_factory),
                                     provider if provider is not None else create_provider())
    conversations = ConversationApplication(application, application.c.conversations)
    app.state.application = application
    app.state.conversations = conversations

    def require_token(authorization: str | None = Header(default=None)) -> None:
        supplied = authorization.removeprefix("Bearer ") if authorization else ""
        if not authorization or not authorization.startswith("Bearer ") or not hmac.compare_digest(supplied, access_token):
            raise HTTPException(status_code=401, detail="未授权。")

    auth = [Depends(require_token)]

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_, error: RequestValidationError):
        details = [_safe_validation_detail(item) for item in error.errors()]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(StudyOSError)
    async def studyos_error(_, error: StudyOSError):
        return JSONResponse(status_code=400, content={"detail": str(error)})

    @app.exception_handler(AIError)
    async def ai_error(_, error: AIError):
        return JSONResponse(status_code=503, content={"detail": friendly_ai_error(error)})

    @app.get("/api/v1/status", dependencies=auth)
    def status():
        return {"service": "available", "api_version": "v1"}

    @app.get("/api/v1/context", dependencies=auth)
    def context():
        return application.active_context()

    @app.post("/api/v1/ai/interact", dependencies=auth)
    def interact(request: InteractionRequest):
        return application.interact(request)

    @app.post("/api/v1/ai/confirm", dependencies=auth)
    def confirm(request: ConfirmRequest):
        if request.conversation_id is not None:
            application.c.conversations.get(request.conversation_id)
        result = application.confirm(request.proposal_id)
        if request.conversation_id is None:
            return result
        data = result.model_dump()
        try:
            message = application.c.conversations.append_assistant_event(
                request.conversation_id, result.message)
            data["assistant_message_id"] = message.id
        except Exception:
            LOGGER.warning("确认结果已执行，但对话历史追加失败", exc_info=True)
        return data

    def conversation_data(item):
        course = application.c.courses.get_course(item.course_id) if item.course_id else None
        return {"id": item.id, "course_id": item.course_id,
                "course_name": course.name if course else None, "title": item.title,
                "summary": item.summary, "summary_upto_message_id": item.summary_upto_message_id,
                "active_visual_message_id": item.active_visual_message_id,
                "created_at": item.created_at, "updated_at": item.updated_at}

    def message_data(item):
        return {"id": item.id, "conversation_id": item.conversation_id,
                "role": item.role, "content": item.content, "created_at": item.created_at,
                "client_message_id": item.client_message_id,
                "reply_to_message_id": item.reply_to_message_id,
                "attachments": [{"id": attachment.id,
                                 "filename": attachment.original_filename,
                                 "mime_type": attachment.mime_type,
                                 "file_size": attachment.file_size,
                                 "url": f"/api/v1/conversation-attachments/{attachment.id}"}
                                 | {"thumbnail_url": f"/api/v1/conversation-attachments/{attachment.id}/thumbnail"}
                                for attachment in item.attachments]}

    @app.get("/api/v1/courses", dependencies=auth)
    def list_courses():
        return [{"id": item.id, "name": item.name}
                for item in application.c.courses.list_courses()]

    @app.get("/api/v1/conversations", dependencies=auth)
    def list_conversations(query: str = "", course_id: int | None = None):
        return [conversation_data(item) for item in
                application.c.conversations.list(query=query, course_id=course_id)]

    @app.post("/api/v1/conversations/turns", dependencies=auth)
    def send_conversation_turn(request: ConversationTurnRequest):
        return conversations.send(request)

    @app.get("/api/v1/conversations/{conversation_id}", dependencies=auth)
    def get_conversation(conversation_id: int):
        return conversation_data(application.c.conversations.get(conversation_id))

    @app.get("/api/v1/conversations/{conversation_id}/messages", dependencies=auth)
    def list_conversation_messages(conversation_id: int, before_id: int | None = None,
                                   limit: int = Query(default=30, ge=1, le=100)):
        rows, has_more = application.c.conversations.messages(
            conversation_id, before_id=before_id, limit=limit)
        return {"messages": [message_data(item) for item in rows],
                "has_more": has_more, "next_before_id": rows[0].id if has_more and rows else None}

    @app.post("/api/v1/conversations/{conversation_id}/course", dependencies=auth)
    @app.patch("/api/v1/conversations/{conversation_id}/course", dependencies=auth)
    def update_conversation_course(conversation_id: int, request: ConversationCourseRequest):
        return conversation_data(application.c.conversations.update_course(
            conversation_id, request.course_id))

    @app.post("/api/v1/conversations/{conversation_id}/visual/stop", dependencies=auth)
    def stop_conversation_visual(conversation_id: int):
        return conversation_data(application.c.conversations.stop_visual(conversation_id))

    @app.get("/api/v1/conversations/{conversation_id}/insights", dependencies=auth)
    def list_conversation_insights(conversation_id: int):
        return [{"id": item.id, "insight_type": item.insight_type,
                 "target_id": item.target_id, "content": item.content,
                 "status": item.status, "source": item.source,
                 "evidence_message_ids": item.evidence_message_ids}
                for item in application.c.conversations.insights(conversation_id)]

    @app.patch("/api/v1/conversations/{conversation_id}/insights/{insight_id}", dependencies=auth)
    def update_conversation_insight(conversation_id: int, insight_id: int,
                                    request: ConversationInsightStatusRequest):
        return conversations.update_insight_status(conversation_id, insight_id, request.status)

    @app.get("/api/v1/conversation-attachments/{attachment_id}", dependencies=auth)
    def get_conversation_attachment(attachment_id: int):
        item, content = application.c.conversations.attachment(attachment_id)
        return Response(content, media_type=item.mime_type,
                        headers={"Cache-Control": "private, no-store",
                                 "X-Content-Type-Options": "nosniff"})

    @app.get("/api/v1/conversation-attachments/{attachment_id}/thumbnail", dependencies=auth)
    def get_conversation_thumbnail(attachment_id: int):
        _, content = application.c.conversations.attachment(attachment_id)
        with Image.open(io.BytesIO(content)) as opened:
            thumbnail = ImageOps.exif_transpose(opened)
            thumbnail.thumbnail((320, 320))
            output = io.BytesIO()
            thumbnail.convert("RGB").save(output, format="JPEG", quality=78)
        return Response(output.getvalue(), media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store",
                                 "X-Content-Type-Options": "nosniff"})

    @app.post("/api/v1/classroom/summaries/{session_id}/retry", dependencies=auth)
    def retry_class_summary(session_id: int, conversation_id: int | None = None):
        if conversation_id is not None:
            application.c.conversations.get(conversation_id)
        result = application.retry_class_summary(session_id)
        if conversation_id is None:
            return result
        data = result.model_dump()
        try:
            message = application.c.conversations.append_assistant_event(
                conversation_id, result.message)
            data["assistant_message_id"] = message.id
        except Exception:
            LOGGER.warning("课堂总结已生成，但对话历史追加失败", exc_info=True)
        return data

    @app.post("/api/v1/ai/edit", dependencies=auth)
    def edit(request: EditRequest):
        return application.edit(request)

    @app.post("/api/v1/attachments/images/validate", dependencies=auth)
    def validate_images(images: list[ImageInput]):
        uploads = decode_images(images)
        return {"valid": True, "count": len(uploads)}

    @app.get("/api/v1/courses/{course_id}", dependencies=auth)
    def get_course(course_id: int):
        item = application.c.courses.get_course(course_id)
        if item is None:
            raise HTTPException(404, "课程不存在。")
        return {"id": item.id, "name": item.name}

    @app.get("/api/v1/problems/{problem_id}", dependencies=auth)
    def get_problem(problem_id: int):
        item = application.c.problems.get_problem(problem_id)
        if item is None:
            raise HTTPException(404, "题目不存在。")
        return {"id": item.id, "course_id": item.course_id, "question": item.question,
                "chapter": item.chapter, "answer": item.answer, "difficulty": item.difficulty}

    @app.get("/api/v1/mistakes/{mistake_id}", dependencies=auth)
    def get_mistake(mistake_id: int):
        item = application.c.mistakes.get_mistake(mistake_id)
        if item is None:
            raise HTTPException(404, "错题不存在。")
        return {"id": item.id, "problem_id": item.problem_id,
                "mistake_type": item.mistake_type, "mistake_reason": item.mistake_reason}

    return app


def load_app() -> FastAPI:
    """由 uvicorn 工厂模式创建，避免导入时读取正式密钥。"""
    return create_app()
