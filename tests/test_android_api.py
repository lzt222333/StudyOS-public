"""Android API 的认证、课堂和提案闭环；全部使用临时 SQLite 与假 Provider。"""

import base64
import io

from fastapi.testclient import TestClient
from PIL import Image

from studyos.ai.classroom_types import ClassSessionSummary
from studyos.ai.provider import AITimeoutError
from studyos.ai.types import StudyOSAIAnswer
from studyos.api.app import create_app
from studyos.api.application import ProblemDraft, MistakeDraft, StudyOSCapabilities
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.problem_attachment_service import ProblemAttachmentService
from studyos.storage.attachment_storage import AttachmentStorage


TOKEN = "test-only-token-with-more-than-32-characters"


class Provider:
    def __init__(self):
        self.requests = []
        self.fail_summary = False

    def generate_structured(self, request, model):
        self.requests.append(request)
        if model is StudyOSAIAnswer:
            return StudyOSAIAnswer(answer="叠加定理可逐个电源分析。", evidence_keys=[], limitations=[])
        if model is ProblemDraft:
            return ProblemDraft(question="求电路等效电阻", difficulty=3)
        if model is MistakeDraft:
            return MistakeDraft(mistake_type="概念错误", mistake_reason="电流源置零处理错误")
        if model is ClassSessionSummary:
            if self.fail_summary:
                raise AITimeoutError("Fake timeout")
            return ClassSessionSummary(session_summary="讨论了叠加定理。", topics=["叠加定理"],
                questions_asked=["独立电源如何处理？"], unresolved_points=["受控源的处理"],
                next_steps=["复习电源置零"])
        raise AssertionError(model)


def setup(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    KnowledgePointService(session_factory).create_knowledge_point(course.id, "叠加定理")
    MemoryService(session_factory).upsert_course_memory(course.id,
        recurring_confusions="电流源置零时容易误用开路规则")
    provider = Provider()
    attachment = ProblemAttachmentService(session_factory, storage=AttachmentStorage(tmp_path / "attachments"))
    app = create_app(session_factory=session_factory, provider=provider, token=TOKEN,
                     capabilities=StudyOSCapabilities(session_factory, attachment))
    return TestClient(app), provider, course


def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def send(client, text, **extra):
    return client.post("/api/v1/ai/interact", headers=auth(), json={"text": text, **extra})


def picture():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    return {"filename": "board.png", "content_type": "image/png",
            "data_base64": base64.b64encode(buffer.getvalue()).decode()}


def test_confirmed_classroom_summary_is_in_conversation_history(session_factory, tmp_path):
    client, _, course = setup(session_factory, tmp_path)
    started = client.post("/api/v1/conversations/turns", headers=auth(), json={
        "text": "开始电路基础课堂", "client_message_id": "class-start-1",
        "course_id": course.id,
    }).json()
    conversation_id = started["conversation_id"]
    ending = client.post("/api/v1/conversations/turns", headers=auth(), json={
        "text": "下课了", "client_message_id": "class-end-1",
        "conversation_id": conversation_id,
    }).json()
    confirmed = client.post("/api/v1/ai/confirm", headers=auth(), json={
        "proposal_id": ending["confirmation"]["proposal_id"],
        "conversation_id": conversation_id,
    })
    assert confirmed.status_code == 200
    assert confirmed.json()["assistant_message_id"]
    page = client.get(f"/api/v1/conversations/{conversation_id}/messages",
                      headers=auth()).json()["messages"]
    assert page[-1]["role"] == "assistant"
    assert page[-1]["content"] == confirmed.json()["message"]


def test_auth_and_context(session_factory, tmp_path):
    client, _, _ = setup(session_factory, tmp_path)
    assert client.get("/api/v1/status").status_code == 401
    assert client.get("/api/v1/context", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/v1/status", headers=auth()).json() == {"service": "available", "api_version": "v1"}


def test_text_photo_classroom_and_summary(session_factory, tmp_path):
    client, provider, course = setup(session_factory, tmp_path)
    answer = send(client, "叠加定理到底是什么意思？")
    assert answer.status_code == 200
    assert answer.json()["message"] == "叠加定理可逐个电源分析。"
    assert provider.requests[-1].context.scope == f"course:{course.id}"
    assert any(item.kind == "memory" for item in provider.requests[-1].context.items)
    started = send(client, "开始电路基础课堂")
    assert started.json()["active_context"]["course_id"] == course.id
    image = picture()
    assert client.post("/api/v1/attachments/images/validate", headers=auth(), json=[image]).json()["valid"]
    photo = send(client, "这里为什么这样？", images=[image])
    assert photo.status_code == 200
    assert len(provider.requests[-1].context.images) == 1
    followup = send(client, "还是没懂", images=[image])
    assert len(provider.requests[-1].context.images) == 1
    assert followup.json()["active_context"]["classroom_id"]
    ending = send(client, "下课了").json()["confirmation"]
    assert ending["proposal_id"]
    assert ending["type"] == "end_classroom"
    assert client.get("/api/v1/context", headers=auth()).json()["classroom_id"]
    finished = client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": ending["proposal_id"]})
    assert finished.status_code == 200
    assert "讨论了叠加定理" in finished.json()["message"]
    for line in ("本节涉及：叠加定理", "重点问题：独立电源如何处理？",
                 "未解决内容：受控源的处理", "下一步建议：复习电源置零"):
        assert line in finished.json()["message"]
        assert line in finished.json()["entities"][0]["detail"]
    assert finished.json()["active_context"]["classroom_id"] is None
    assert client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": ending["proposal_id"]}).status_code == 400


def test_problem_and_mistake_confirm_protected_fields(session_factory, tmp_path):
    client, _, course = setup(session_factory, tmp_path)
    started = send(client, "开始电路基础课堂")
    assert started.status_code == 200
    image = picture()
    draft = send(client, "把这道题记下来", images=[image], conversation_context=[
        {"role": "user", "content": "这里为什么这样？"}]).json()["confirmation"]
    assert draft["type"] == "problem"
    assert draft["preview"]["课程"] == "电路基础"
    assert len(list((tmp_path / "attachments").rglob("*.png"))) == 0
    assert client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": draft["proposal_id"],
        "resolved": True, "difficulty": 5}).status_code == 422
    edited = client.post("/api/v1/ai/edit", headers=auth(), json={"proposal_id": draft["proposal_id"],
        "chapter": "线性电路定理"}).json()["confirmation"]
    assert edited["preview"]["章节"] == "线性电路定理"
    assert client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": draft["proposal_id"]}).status_code == 400
    saved = client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": edited["proposal_id"]}).json()
    problem_id = saved["entities"][0]["id"]
    assert client.get(f"/api/v1/problems/{problem_id}", headers=auth()).json()["difficulty"] == 3
    assert client.get(f"/api/v1/problems/{problem_id}", headers=auth()).json()["chapter"] == "线性电路定理"
    assert len(list((tmp_path / "attachments").rglob("*.png"))) == 1
    mistake = send(client, "这题我做错了", active_entity={"problem_id": problem_id}).json()["confirmation"]
    assert mistake["type"] == "mistake"
    confirmed = client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": mistake["proposal_id"]}).json()
    mistake_id = confirmed["entities"][0]["id"]
    detail = client.get(f"/api/v1/mistakes/{mistake_id}", headers=auth()).json()
    assert detail["mistake_type"] == "概念错误"
    assert detail["mistake_reason"] == "电流源置零处理错误"
    assert client.get(f"/api/v1/courses/{course.id}", headers=auth()).json()["name"] == "电路基础"


def test_class_summary_failure_ends_session_and_can_retry(session_factory, tmp_path):
    client, provider, _ = setup(session_factory, tmp_path)
    session_id = send(client, "开始电路基础课堂").json()["active_context"]["classroom_id"]
    proposal = send(client, "下课了").json()["confirmation"]
    provider.fail_summary = True
    failed = client.post("/api/v1/ai/confirm", headers=auth(),
                         json={"proposal_id": proposal["proposal_id"]})
    assert failed.status_code == 200
    assert failed.json()["summary_retry_session_id"] == session_id
    assert failed.json()["active_context"]["classroom_id"] is None
    assert client.app.state.application.c.classroom.get_session(session_id).summary is None
    assert MemoryService(session_factory).get_learning_episode_by_external_id(
        f"class-session-summary:{session_id}") is None
    provider.fail_summary = False
    retried = client.post(f"/api/v1/classroom/summaries/{session_id}/retry", headers=auth(), json={})
    assert retried.status_code == 200
    assert retried.json()["summary_retry_session_id"] is None
    assert "讨论了叠加定理" in retried.json()["message"]
    assert MemoryService(session_factory).get_learning_episode_by_external_id(
        f"class-session-summary:{session_id}") is not None
    assert client.post(f"/api/v1/classroom/summaries/{session_id}/retry", headers=auth(), json={}).status_code == 400


def test_invalid_image_and_ambiguous_course(session_factory, tmp_path):
    client, _, _ = setup(session_factory, tmp_path)
    assert send(client, "这里为什么这样？", images=[{
        "filename": "x.png", "content_type": "image/png", "data_base64": base64.b64encode(b"bad").decode()
    }]).status_code == 400
    assert send(client, "开始数学课堂").json()["message"] == "要开始哪门课程的课堂？"


def test_attachment_failure_rolls_back_problem(session_factory, tmp_path):
    client, _, course = setup(session_factory, tmp_path)
    app = client.app.state.application
    def fail(*_):
        raise RuntimeError("fake storage failure")
    app.c.attachments.add_images = fail
    draft = send(client, "把这道题记下来", images=[picture()], active_course_id=course.id,
        conversation_context=[{"role": "user", "content": "题面"}]).json()["confirmation"]
    try:
        client.post("/api/v1/ai/confirm", headers=auth(), json={"proposal_id": draft["proposal_id"]})
    except RuntimeError:
        pass
    assert app.c.problems.list_problems() == []


def test_seven_scenarios_in_one_conversation(session_factory, tmp_path):
    client, provider, course = setup(session_factory, tmp_path)
    assert send(client, "叠加定理到底是什么意思？").status_code == 200
    assert send(client, "开始电路基础课堂").json()["active_context"]["course_id"] == course.id
    image = picture()
    assert send(client, "这里为什么这样？", images=[image]).status_code == 200
    assert send(client, "还是没懂", images=[image], conversation_context=[
        {"role": "user", "content": "这里为什么这样？"},
        {"role": "assistant", "content": "叠加定理可逐个电源分析。"}]).status_code == 200
    proposal = send(client, "把这道题记下来", images=[image], conversation_context=[
        {"role": "user", "content": "这里为什么这样？"}]).json()["confirmation"]
    saved = client.post("/api/v1/ai/confirm", headers=auth(),
        json={"proposal_id": proposal["proposal_id"]}).json()
    problem_id = saved["entities"][0]["id"]
    proposal = send(client, "这题我做错了", active_entity={"problem_id": problem_id}).json()["confirmation"]
    saved = client.post("/api/v1/ai/confirm", headers=auth(),
        json={"proposal_id": proposal["proposal_id"]}).json()
    assert saved["entities"][0]["type"] == "mistake"
    proposal = send(client, "下课了").json()["confirmation"]
    ended = client.post("/api/v1/ai/confirm", headers=auth(),
        json={"proposal_id": proposal["proposal_id"]}).json()
    assert ended["entities"][0]["type"] == "class_summary"
    assert MemoryService(session_factory).get_learning_episode_by_external_id(
        f"class-session-summary:{ended['entities'][0]['id']}") is not None
    assert len(provider.requests) == 6
