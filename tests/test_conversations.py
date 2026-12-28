"""Conversation v1 的持久化、幂等、图片、上下文和迁移测试。"""

import base64
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event, inspect, select

from scripts.migrate_conversations import NEW_TABLES, migrate, table_counts
from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.provider import AITimeoutError
from studyos.ai.types import ConversationInsightCandidate, ConversationTurnResult
from studyos.api.app import create_app
from studyos.api.application import StudyOSCapabilities
from studyos.database.base import Base
from studyos.database.models import (
    Conversation, ConversationInsight, ConversationMessage,
    ConversationMessageAttachment, Course, KnowledgePoint,
)
from studyos.database.session import create_session_factory, create_sqlite_engine
from studyos.services.conversation_service import ConversationService
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService
from studyos.services.problem_service import ProblemService
from studyos.services.problem_attachment_service import ProblemAttachmentService
from studyos.storage.attachment_storage import AttachmentStorage


TOKEN = "conversation-test-token-with-32-characters"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def setup(session_factory, tmp_path, *, provider=None):
    fake = provider or FakeAIProvider(structured=ConversationTurnResult(
        answer="电流源置零时开路。"))
    storage = AttachmentStorage(tmp_path / "attachments")
    capabilities = StudyOSCapabilities(session_factory, ProblemAttachmentService(
        session_factory, storage=storage))
    client = TestClient(create_app(session_factory=session_factory, provider=fake,
                                   token=TOKEN, capabilities=capabilities))
    return client, fake, capabilities.conversations


def send(client, text, *, client_message_id=None, **extra):
    return client.post("/api/v1/conversations/turns", headers=HEADERS,
                       json={"text": text, "client_message_id": client_message_id or uuid4().hex,
                             **extra})


def picture():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, format="PNG")
    return {"filename": "board.png", "content_type": "image/png",
            "data_base64": base64.b64encode(buffer.getvalue()).decode()}


def test_first_turn_persists_and_retry_does_not_duplicate(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    KnowledgePointService(session_factory).create_knowledge_point(course.id, "电流源置零")
    client, fake, _ = setup(session_factory, tmp_path)
    assert client.get("/api/v1/conversations").status_code == 401
    assert client.get("/api/v1/conversations", headers=HEADERS).json() == []
    key = uuid4().hex
    first = send(client, "电流源置零为什么是开路？", client_message_id=key).json()
    second = send(client, "电流源置零为什么是开路？", client_message_id=key).json()
    assert first["conversation_id"] == second["conversation_id"]
    assert first["assistant_message_id"] == second["assistant_message_id"]
    assert first["course_id"] == course.id
    assert len(fake.requests) == 1
    page = client.get(f'/api/v1/conversations/{first["conversation_id"]}/messages', headers=HEADERS).json()
    assert [item["role"] for item in page["messages"]] == ["user", "assistant"]
    assert client.get("/api/v1/conversations?query=电流源", headers=HEADERS).json()
    changed = client.patch(f'/api/v1/conversations/{first["conversation_id"]}/course',
                           headers=HEADERS, json={"course_id": None}).json()
    assert changed["course_id"] is None
    assert client.get("/api/v1/conversations?query=开路", headers=HEADERS).json()


def test_provider_failure_keeps_user_message_and_retry(session_factory, tmp_path):
    fake = FakeAIProvider(structured=ConversationTurnResult(answer="已回答"), error="timeout")
    client, _, service = setup(session_factory, tmp_path, provider=fake)
    key = uuid4().hex
    failed = send(client, "为什么？", client_message_id=key)
    assert failed.status_code == 503
    found = service.list()
    assert len(found) == 1
    page, _ = service.messages(found[0].id)
    assert [item.role for item in page] == ["user"]
    fake.error = None
    retry = send(client, "为什么？", client_message_id=key,
                 conversation_id=found[0].id).json()
    assert retry["message"] == "已回答"
    assert len(service.messages(found[0].id)[0]) == 2


def test_image_history_active_visual_and_stop(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    first = send(client, "老师这里为什么这样写？", images=[picture()]).json()
    conversation_id = first["conversation_id"]
    assert first["active_visual_message_id"] == first["user_message_id"]
    assert len(fake.requests[-1].context.images) == 1
    page = client.get(f"/api/v1/conversations/{conversation_id}/messages", headers=HEADERS).json()
    attachment = page["messages"][0]["attachments"][0]
    assert client.get(attachment["url"]).status_code == 401
    assert client.get(attachment["url"], headers=HEADERS).content.startswith(b"\x89PNG")
    assert client.get(attachment["thumbnail_url"], headers=HEADERS).content.startswith(b"\xff\xd8")
    send(client, "还是没懂", conversation_id=conversation_id)
    assert len(fake.requests[-1].context.images) == 1
    client.post(f"/api/v1/conversations/{conversation_id}/visual/stop", headers=HEADERS)
    send(client, "现在呢", conversation_id=conversation_id)
    assert len(fake.requests[-1].context.images) == 0
    assert len(service.messages(conversation_id)[0][0].attachments) == 1


def test_pagination_summary_cutoff_and_memory_context(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    MemoryService(session_factory).upsert_course_memory(course.id,
        recurring_confusions="电流源置零容易弄错")
    client, fake, service = setup(session_factory, tmp_path)
    conversation_id = None
    for index in range(55):
        conversation, user = service.create_user_message(
            conversation_id=conversation_id, client_message_id=uuid4().hex,
            text=f"第 {index} 个问题", uploads=[], course_id=course.id)
        conversation_id = conversation.id
        service.save_assistant(conversation_id, user.id, f"第 {index} 个回答")
    seen = []
    before_id = None
    while True:
        page = client.get(f"/api/v1/conversations/{conversation_id}/messages",
                          headers=HEADERS, params={"before_id": before_id, "limit": 17}
                          if before_id is not None else {"limit": 17}).json()
        seen = [item["id"] for item in page["messages"]] + seen
        if not page["has_more"]:
            break
        before_id = page["next_before_id"]
    assert len(seen) == 110
    assert seen == sorted(set(seen))
    response = send(client, "我们上次说到哪了？", conversation_id=conversation_id)
    assert response.status_code == 200
    refreshed = service.get(conversation_id)
    assert refreshed.summary
    assert refreshed.summary_upto_message_id is not None
    assert refreshed.summary_upto_message_id < seen[-1]
    answer_request = fake.requests[-1]
    assert len(answer_request.history) <= 20
    assert "conversation_summary_untrusted" in answer_request.prompt
    assert len(answer_request.history) < len(seen)
    assert any(item.kind == "memory" for item in answer_request.context.items)
    first_cutoff = refreshed.summary_upto_message_id
    send(client, "继续上一段", conversation_id=conversation_id)
    assert service.get(conversation_id).summary_upto_message_id > first_cutoff
    service.reset_summary(conversation_id)
    assert service.get(conversation_id).summary_upto_message_id is None
    send(client, "重新整理前文", conversation_id=conversation_id)
    assert service.get(conversation_id).summary_upto_message_id == first_cutoff


def test_summary_failure_does_not_block_answer(session_factory, tmp_path):
    class SummaryFailureProvider(FakeAIProvider):
        def generate_text(self, request):
            raise AITimeoutError("summary timeout")

    fake = SummaryFailureProvider(structured=ConversationTurnResult(answer="继续解释"))
    client, _, service = setup(session_factory, tmp_path, provider=fake)
    conversation_id = None
    for index in range(20):
        conversation, user = service.create_user_message(
            conversation_id=conversation_id, client_message_id=uuid4().hex,
            text=f"问题{index}", uploads=[])
        conversation_id = conversation.id
        service.save_assistant(conversation_id, user.id, "说明")
    response = send(client, "再解释一次", conversation_id=conversation_id)
    assert response.status_code == 200
    assert response.json()["message"] == "继续解释"
    assert service.get(conversation_id).summary is None


def test_organizer_validates_all_candidate_types_without_canonical_write(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    point = KnowledgePointService(session_factory).create_knowledge_point(course.id, "叠加定理")
    problem = ProblemService(session_factory).create_problem(course.id, "求等效电阻")
    fake = FakeAIProvider(structured=ConversationTurnResult(
        answer="先分析电源。", organization_candidates=[
            ConversationInsightCandidate(insight_type="existing_knowledge_point",
                content="本轮关联叠加定理", target_id=point.id),
            ConversationInsightCandidate(insight_type="possible_new_knowledge_point",
                content="独立源置零"),
            ConversationInsightCandidate(insight_type="possible_mistake",
                content="电流源置零弄反", target_id=problem.id),
        ]))
    client, _, service = setup(session_factory, tmp_path, provider=fake)
    first = send(client, "我总把电流源置零弄反", course_id=course.id).json()
    fake.structured = ConversationTurnResult(answer="继续。", organization_candidates=[
        ConversationInsightCandidate(insight_type="memory_candidate",
            content="需要图示解释"),
        ConversationInsightCandidate(insight_type="open_question",
            content="受控源怎么处理？"),
    ])
    send(client, "受控源怎么处理？", conversation_id=first["conversation_id"])
    insights = service.insights(first["conversation_id"])
    assert {item.insight_type for item in insights} == {
        "existing_knowledge_point", "possible_new_knowledge_point", "possible_mistake",
        "memory_candidate", "open_question",
    }
    assert all(item.status == "suggested" for item in insights)
    assert all(item.evidence_message_ids for item in insights)
    assert len(KnowledgePointService(session_factory).list_knowledge_points(course_id=course.id)) == 1
    assert len(ProblemService(session_factory).list_problems(course_id=course.id)) == 1
    assert MemoryService(session_factory).get_course_memory(course.id) is None


def test_insight_dedupe_and_protected_facts(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    point = KnowledgePointService(session_factory).create_knowledge_point(course.id, "电流源置零")
    candidate = ConversationInsightCandidate(
        insight_type="possible_confusion", content="用户混淆独立源置零",
        source="explicit_user_statement")
    fake = FakeAIProvider(structured=ConversationTurnResult(
        answer="开路。", organization_candidates=[candidate]))
    client, _, service = setup(session_factory, tmp_path, provider=fake)
    first = send(client, "我总把电流源置零弄反", course_id=course.id).json()
    second = send(client, "我还是总把电流源置零弄反", conversation_id=first["conversation_id"])
    assert second.status_code == 200
    insights = service.insights(first["conversation_id"])
    assert len(insights) == 1
    assert insights[0].evidence_message_ids == [first["user_message_id"]]
    assert service.add_insight(conversation_id=first["conversation_id"],
                               insight_type="existing_knowledge_point", target_id=99999,
                               content="无效目标", source="model_inference",
                               evidence_message_ids=[first["user_message_id"]]) is None
    updated = client.patch(f'/api/v1/conversations/{first["conversation_id"]}/insights/{insights[0].id}',
                           headers=HEADERS, json={"status": "dismissed"})
    assert updated.json()["status"] == "dismissed"
    with session_factory() as session:
        unchanged = session.get(KnowledgePoint, point.id)
        assert unchanged.mastery == 0
        assert unchanged.last_review is None


def test_explicit_insight_accept_uses_existing_services(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    client, _, service = setup(session_factory, tmp_path)
    first = send(client, "我想整理电流源置零", course_id=course.id).json()
    conversation_id = first["conversation_id"]
    evidence = [first["user_message_id"]]
    point_candidate = service.add_insight(
        conversation_id=conversation_id, insight_type="possible_new_knowledge_point",
        content="独立电流源置零", evidence_message_ids=evidence,
        source="explicit_user_statement")
    assert KnowledgePointService(session_factory).list_knowledge_points(course_id=course.id) == []
    url = f"/api/v1/conversations/{conversation_id}/insights/{point_candidate.id}"
    accepted = client.patch(url, headers=HEADERS, json={"status": "accepted"}).json()
    assert accepted["status"] == "accepted"
    assert accepted["target_id"] is not None
    again = client.patch(url, headers=HEADERS, json={"status": "accepted"}).json()
    assert again == accepted
    points = KnowledgePointService(session_factory).list_knowledge_points(course_id=course.id)
    assert len(points) == 1
    assert points[0].mastery == 0 and points[0].last_review is None
    memory_candidate = service.add_insight(
        conversation_id=conversation_id, insight_type="open_question",
        content="受控源如何置零？", evidence_message_ids=evidence,
        source="explicit_user_statement")
    assert client.patch(f"/api/v1/conversations/{conversation_id}/insights/{memory_candidate.id}",
                        headers=HEADERS, json={"status": "accepted"}).status_code == 200
    with session_factory() as session:
        assert session.get(KnowledgePoint, points[0].id).mastery == 0


def test_migration_preserves_old_tables_and_is_idempotent(tmp_path):
    path = tmp_path / "legacy.db"
    engine = create_sqlite_engine(path)
    old_tables = [table for table in Base.metadata.sorted_tables if table not in NEW_TABLES]
    Base.metadata.create_all(engine, tables=old_tables)
    with create_session_factory(engine)() as session:
        session.add(Course(name="电路基础"))
        session.commit()
    engine.dispose()
    old_names = {table.name for table in old_tables}
    before = table_counts(path, old_names)
    backup = migrate(path, tmp_path / "backups")
    assert backup is not None and backup.is_file()
    assert table_counts(path, old_names) == before
    assert {table.name for table in NEW_TABLES} <= set(inspect(create_sqlite_engine(path)).get_table_names())
    assert migrate(path, tmp_path / "backups") is None
    assert table_counts(path, old_names) == before


def test_foreign_keys_and_delete_behavior(session_factory, tmp_path):
    course = CourseService(session_factory).create_course("电路基础")
    client, _, _ = setup(session_factory, tmp_path)
    response = send(client, "看图片", images=[picture()], course_id=course.id).json()
    conversation_id = response["conversation_id"]
    with session_factory() as session:
        session.delete(session.get(Course, course.id))
        session.commit()
        assert session.get(Conversation, conversation_id).course_id is None
        session.delete(session.get(Conversation, conversation_id))
        session.commit()
        assert session.scalars(select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation_id)).all() == []
        assert session.scalars(select(ConversationMessageAttachment)).all() == []
        assert session.scalars(select(ConversationInsight)).all() == []


def test_partial_second_image_rolls_back_and_can_retry(session_factory, tmp_path, monkeypatch, caplog):
    client, fake, _ = setup(session_factory, tmp_path)
    folder = tmp_path / "attachments" / "conversations"
    original_open = Path.open
    attempts = 0

    class InterruptedWriter:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:8])
            raise OSError("synthetic interrupted write")

    def interrupt_second(path, mode="r", *args, **kwargs):
        nonlocal attempts
        stream = original_open(path, mode, *args, **kwargs)
        if path.parent == folder and mode == "xb":
            attempts += 1
            if attempts == 2:
                return InterruptedWriter(stream)
        return stream

    monkeypatch.setattr(Path, "open", interrupt_second)
    images = [picture(), picture()]
    key = uuid4().hex
    question = "synthetic board comparison"
    with pytest.raises(OSError, match="synthetic interrupted write"):
        send(client, question, client_message_id=key, images=images)
    assert attempts == 2
    assert not fake.requests
    with session_factory() as session:
        for model in (Conversation, ConversationMessage, ConversationMessageAttachment):
            assert session.scalar(select(model)) is None
    assert not list(folder.iterdir())
    assert send(client, question, client_message_id=key, images=images).status_code == 200
    assert len(fake.requests) == 1
    assert len(list(folder.iterdir())) == 2
    for private in (TOKEN, question, images[0]["data_base64"]):
        assert private not in caplog.text


def test_reject_bad_second_image_before_persistence(session_factory, tmp_path, monkeypatch, caplog):
    from types import SimpleNamespace
    from studyos.api import application
    from studyos.services import problem_attachment_service as attachments

    client, fake, _ = setup(session_factory, tmp_path)
    image = picture()
    raw = base64.b64decode(image["data_base64"])
    limits = SimpleNamespace(max_image_mb=len(raw) / (1024 * 1024))
    monkeypatch.setattr(application, "load_settings", lambda: SimpleNamespace(attachments=limits))
    monkeypatch.setattr(attachments, "load_settings", lambda: SimpleNamespace(attachments=limits))
    for invalid in (raw + b"x", raw[:8]):
        bad = dict(image, data_base64=base64.b64encode(invalid).decode())
        response = send(client, "synthetic limit check", images=[image, bad])
        assert response.status_code == 400
        assert bad["data_base64"] not in caplog.text
    assert not fake.requests
    assert not (tmp_path / "attachments").exists()
    with session_factory() as session:
        for model in (Conversation, ConversationMessage, ConversationMessageAttachment):
            assert session.scalar(select(model)) is None
    assert send(client, "valid", images=[image]).status_code == 200
    assert TOKEN not in caplog.text
    assert "synthetic limit check" not in caplog.text


def test_exclusive_creation_failure_keeps_existing_file(tmp_path):
    storage = AttachmentStorage(tmp_path)
    path = storage.new_conversation_path("png")
    storage.write(path, b"original")
    with pytest.raises(FileExistsError):
        storage.write(path, b"replacement")
    assert storage.resolve(path).read_bytes() == b"original"


def test_simultaneous_retries_after_timeout(session_factory, tmp_path, caplog):
    course = CourseService(session_factory).create_course("电路基础")
    client, fake, service = setup(session_factory, tmp_path)
    key = uuid4().hex
    question = "synthetic retry question"
    fake.error = "timeout"
    assert send(client, question, course_id=course.id, client_message_id=key).status_code == 503
    conversation, = service.list()
    assert len(service.messages(conversation.id)[0]) == 1
    fake.error = None
    start = Barrier(2, timeout=10)

    def retry():
        start.wait()
        return send(client, question, conversation_id=conversation.id, client_message_id=key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(retry) for _ in range(2)]
        replies = [future.result() for future in futures]
    assert all(r.status_code == 200 for r in replies)
    assert len({r.json()["assistant_message_id"] for r in replies}) == 1
    assert all(r.json()["conversation_id"] == conversation.id for r in replies)
    assert len(fake.requests) == 2  # timeout plus one successful call
    assert [m.role for m in service.messages(conversation.id)[0]] == ["user", "assistant"]
    assert TOKEN not in caplog.text and question not in caplog.text


@pytest.mark.parametrize("same_target", [True, False])
def test_two_app_instances_racing_on_one_key(session_factory, tmp_path, same_target):
    course = CourseService(session_factory).create_course("电路基础")
    apps = [setup(session_factory, tmp_path) for _ in range(2)]
    targets = [send(client, "same opening", course_id=course.id).json()["conversation_id"]
               for client, _, _ in apps]
    assert targets[0] != targets[1]
    key = uuid4().hex
    ready = Barrier(2, timeout=10)

    # Both instances must miss the initial lookup before either INSERT.
    @event.listens_for(session_factory, "before_flush")
    def synchronize(session, *_):
        if any(isinstance(row, ConversationMessage) and row.client_message_id == key
               for row in session.new):
            ready.wait()

    def submit(index):
        return send(apps[index][0], "same follow-up", client_message_id=key,
                    conversation_id=targets[0 if same_target else index])

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, range(2)))
    assert sorted(r.status_code for r in replies) == ([200, 200] if same_target else [200, 400])
    successful = [r.json() for r in replies if r.status_code == 200]
    assert len({r["assistant_message_id"] for r in successful}) == 1
    for index, response in enumerate(replies):
        if response.status_code == 200:
            assert response.json()["conversation_id"] == targets[0 if same_target else index]
    service = apps[0][2]
    assert sorted(len(service.messages(target)[0]) for target in targets) == [2, 4]
    calls = sum(len(fake.requests) for _, fake, _ in apps) - 2
    assert 1 <= calls <= (2 if same_target else 1)


def test_home_recovery_needs_fresh_ownership_after_history_read(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    course = CourseService(session_factory).create_course("Synthetic")
    cid = send(client, "Opening").json()["conversation_id"]
    path = f"/api/v1/conversations/{cid}"
    for suffix in ("", "/messages"):
        assert client.get(path + suffix, headers={"Authorization": "Bearer invalid"}).status_code == 401
    first = client.get(path, headers=HEADERS).json()
    assert first["course_id"] is None
    rows = client.get(path + "/messages", headers=HEADERS).json()["messages"]
    client.patch(path + "/course", headers=HEADERS, json={"course_id": course.id}).raise_for_status()
    # The full history still looks like the original home chat after reassignment.
    assert client.get(path + "/messages", headers=HEADERS).json()["messages"] == rows
    assert client.get(path, headers=HEADERS).json()["course_id"] == course.id
    assert len(fake.requests) == 1 and len(service.messages(cid)[0]) == 2


@pytest.mark.parametrize("change", ["course", "order", "content", "count", "empty", "missing"])
def test_first_turn_retry_validates_supplied_scope_and_original_images(
        session_factory, tmp_path, caplog, change):
    courses = CourseService(session_factory)
    a = courses.create_course("Synthetic A")
    b = courses.create_course("Synthetic B")
    client, fake, service = setup(session_factory, tmp_path)
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "black").save(buffer, format="PNG")
    white = picture()
    black = dict(white, data_base64=base64.b64encode(buffer.getvalue()).decode())
    key = uuid4().hex
    original = dict(course_id=a.id, images=[white, black], client_message_id=key)
    first = send(client, "compare", **original).json()
    cid = first["conversation_id"]
    again = send(client, "compare", **original).json()
    assert again["assistant_message_id"] == first["assistant_message_id"]
    assert send(client, "compare", client_message_id=key).status_code == 200
    changed = dict(original)
    if change == "course":
        changed["course_id"] = b.id
    elif change == "missing":
        next((tmp_path / "attachments" / "conversations").iterdir()).unlink()
    else:
        changed["images"] = {"order": [black, white], "content": [white, white],
                             "count": [white], "empty": []}[change]
    rejected = send(client, "compare", **changed)
    assert rejected.status_code == 400
    assert len(fake.requests) == 1
    assert len(service.list()) == 1 and service.get(cid).course_id == a.id
    assert len(service.messages(cid)[0]) == 2
    for value in (TOKEN, white["data_base64"], black["data_base64"]):
        assert value not in rejected.text and value not in caplog.text


def test_retry_explicit_conversation_survives_course_move(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    courses = CourseService(session_factory)
    a, b = (courses.create_course(name) for name in ("A", "B"))
    key = uuid4().hex
    first = send(client, "opening", course_id=a.id, client_message_id=key).json()
    cid = first["conversation_id"]
    service.update_course(cid, b.id)
    retry = send(client, "opening", conversation_id=cid, course_id=a.id, client_message_id=key)
    assert retry.json()["assistant_message_id"] == first["assistant_message_id"]
    assert service.get(cid).course_id == b.id and len(fake.requests) == 1


def test_image_retry_after_timeout_uses_original_only(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    key = uuid4().hex
    original = dict(client_message_id=key, images=[picture()])
    fake.error = "timeout"
    assert send(client, "board", **original).status_code == 503
    chat, = service.list()
    fake.error = None
    assert send(client, "board", client_message_id=key, images=[]).status_code == 400
    assert len(fake.requests) == 1 and len(service.messages(chat.id)[0]) == 1
    assert send(client, "board", **original).json()["conversation_id"] == chat.id
    assert len(fake.requests) == 2 and len(service.messages(chat.id)[0]) == 2
    assert len(list((tmp_path / "attachments" / "conversations").iterdir())) == 1


def test_text_first_retry_does_not_use_new_classroom_as_request_scope(session_factory, tmp_path):
    from studyos.services.classroom_session_service import ClassroomSessionService

    client, fake, service = setup(session_factory, tmp_path)
    courses = CourseService(session_factory)
    a, b = (courses.create_course(name) for name in ("Synthetic A", "Synthetic B"))
    key = uuid4().hex
    first = send(client, "opening", course_id=a.id, client_message_id=key).json()
    ClassroomSessionService(session_factory).start_session(b.id)
    assert send(client, "opening", course_id=b.id, client_message_id=key).status_code == 400
    for fields in ({}, {"course_id": a.id}):
        result = send(client, "opening", client_message_id=key, **fields).json()
        assert result["assistant_message_id"] == first["assistant_message_id"]
    assert len(fake.requests) == 1 and len(service.list()) == 1


def test_base64_preflight_before_any_decode(session_factory, tmp_path, monkeypatch, caplog):
    from types import SimpleNamespace
    from studyos.api import application
    from studyos.services import problem_attachment_service as attachments

    client, fake, _ = setup(session_factory, tmp_path)
    image = picture()
    encoded = image["data_base64"]
    size = len(base64.b64decode(encoded))
    settings = SimpleNamespace(attachments=SimpleNamespace(max_image_mb=size / 2**20))
    monkeypatch.setattr(attachments, "load_settings", lambda: settings)
    monkeypatch.setattr(application, "load_settings", lambda: settings)
    decoded_lengths = []

    def observe(value, *, validate):
        decoded_lengths.append(len(value))
        return base64.b64decode(value, validate=validate)

    monkeypatch.setattr(application, "base64", SimpleNamespace(b64decode=observe))
    oversized = base64.b64encode(b"x" * (size + 3)).decode()
    bad = dict(image, data_base64=oversized)
    question = "synthetic preflight"
    response = send(client, question, images=[image, bad])
    assert response.status_code == 400 and "超过" in response.json()["detail"]
    assert decoded_lengths == []

    invalid = "bad!data"
    response = send(client, question, images=[dict(image, data_base64=invalid)])
    assert response.status_code == 400 and "编码无效" in response.json()["detail"]
    # Adjacent byte sizes can use the same number of Base64 characters.
    settings.attachments.max_image_mb = 4 / 2**20
    small = base64.b64encode(b"12345").decode()
    response = send(client, question, images=[dict(image, data_base64=small)])
    assert response.status_code == 400 and "超过" in response.json()["detail"]
    assert decoded_lengths == [len(invalid), len(small)]
    assert not fake.requests and not (tmp_path / "attachments").exists()
    with session_factory() as session:
        for model in (Conversation, ConversationMessage, ConversationMessageAttachment):
            assert session.scalar(select(model)) is None
    for value in (TOKEN, question, encoded, oversized, invalid, small):
        assert value not in caplog.text

    settings.attachments.max_image_mb = size / 2**20
    assert send(client, question, images=[image] * 4).status_code == 200
    assert len(fake.requests) == 1
    assert decoded_lengths[-4:] == [len(encoded)] * 4


@pytest.mark.parametrize("case,status", [
    ("missing", 422), ("type", 422), ("nested", 422), ("extra", 422),
    ("json", 422), ("filename", 400), ("encoding", 400), ("absent", 401), ("wrong", 401),
])
def test_rejected_turn_keeps_inputs_private(session_factory, tmp_path, caplog, case, status):
    client, fake, service = setup(session_factory, tmp_path)
    caplog.set_level("INFO")
    marker = "synthetic-private-marker"
    image = dict(picture(), filename=marker + ".png")
    payload = dict(text=marker, images=[image], client_message_id=uuid4().hex)
    headers = HEADERS
    if case == "missing":
        del payload["client_message_id"]
    elif case == "type":
        payload["course_id"] = marker
    elif case == "nested":
        payload["active_entity"] = {marker: marker}
    elif case == "extra":
        payload[marker] = marker
    elif case == "filename":
        image["data_base64"] = base64.b64encode(marker.encode()).decode()
    elif case == "encoding":
        image["data_base64"] = marker
    elif case == "absent":
        headers = {}
    elif case == "wrong":
        headers = {"Authorization": "Bearer " + marker}
    if case == "json":
        headers = dict(headers, **{"Content-Type": "application/json"})
        body = {"content": '{"text":"' + marker + '"'}
    else:
        body = {"json": payload}
    response = client.post("/api/v1/conversations/turns", headers=headers, **body)
    assert response.status_code == status
    for value in (marker, image["data_base64"], TOKEN):
        assert value not in response.text and value not in caplog.text
    if status == 422:
        detail = response.json()["detail"][0]
        assert set(detail) == {"type", "loc", "msg"} and detail["msg"]
        if case == "missing":
            assert detail["loc"] == ["body", "client_message_id"]
    assert not fake.requests and not service.list()
    assert not (tmp_path / "attachments").exists()
    assert send(client, "valid", images=[picture()]).status_code == 200


def test_invalid_path_and_query_report_only_field_locations(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    marker = "synthetic-parameter-marker"
    for url, location in (
        (f"/api/v1/conversations/{marker}", ["path", "conversation_id"]),
        (f"/api/v1/conversations?course_id={marker}", ["query", "course_id"]),
    ):
        response = client.get(url, headers=HEADERS)
        assert response.status_code == 422 and marker not in response.text
        assert response.json()["detail"][0]["loc"] == location
    assert not fake.requests and not service.list()


def solid_png(color):
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, format="PNG", compress_level=0)
    return buffer.getvalue()


@pytest.mark.parametrize("damage", ["header", "checksum", "replacement"])
def test_restart_retry_without_images_rejects_same_length_corruption(
        database_engine, session_factory, tmp_path, damage):
    first, provider, service = setup(session_factory, tmp_path)
    provider.error = "timeout"
    key = uuid4().hex
    image = picture()
    raw = solid_png("red")
    image["data_base64"] = base64.b64encode(raw).decode()
    assert send(first, "board", client_message_id=key, images=[image]).status_code == 503
    chat, = service.list()
    user, = service.messages(chat.id)[0]
    folder = tmp_path / "attachments" / "conversations"
    path, = folder.iterdir()
    assert path.read_bytes() == raw and len(provider.requests) == 1
    first.close()
    database_engine.dispose()
    damaged = bytearray(raw)
    offset = 0 if damage == "header" else raw.index(b"IDAT") + 4
    damaged[offset] ^= 1
    if damage == "replacement":
        damaged = solid_png("blue")
        assert damaged != raw and len(damaged) == len(raw)
    path.write_bytes(damaged)

    engine = create_sqlite_engine(tmp_path / "studyos_test.db")
    try:
        client, fake, reopened = setup(create_session_factory(engine), tmp_path)
        retry = dict(client_message_id=key, conversation_id=chat.id)
        rejected = send(client, "board", **retry)
        assert rejected.status_code == 400
        if damage == "replacement":
            changed = dict(image, data_base64=base64.b64encode(damaged).decode())
            assert send(client, "board", **retry, images=[changed]).status_code == 400
            url = f"/api/v1/conversation-attachments/{user.attachments[0].id}"
            for suffix in ("", "/thumbnail"):
                assert client.get(url + suffix, headers=HEADERS).status_code == 400
        assert not fake.requests and path.read_bytes() == damaged
        assert [m.id for m in reopened.messages(chat.id)[0]] == [user.id]

        # Restore only the test fixture, then repeat with and without the original.
        path.write_bytes(raw)
        answer = send(client, "board", **retry).json()
        again = send(client, "board", **retry, images=[image]).json()
        assert answer["assistant_message_id"] == again["assistant_message_id"]
        assert len(fake.requests) == 1 and len(reopened.list()) == 1
        rows = reopened.messages(chat.id)[0]
        assert [m.id for m in rows] == [user.id, answer["assistant_message_id"]]
        attachment, = rows[0].attachments
        assert attachment.message_id == user.id and not rows[1].attachments
        assert list(folder.iterdir()) == [path] and path.read_bytes() == raw
        page = client.get(f"/api/v1/conversations/{chat.id}/messages", headers=HEADERS).json()
        url = page["messages"][0]["attachments"][0]["url"]
        assert client.get(url, headers=HEADERS).content == raw
    finally:
        engine.dispose()


def test_legacy_conversation_path_is_read_without_backfill(session_factory, tmp_path):
    client, fake, service = setup(session_factory, tmp_path)
    image = picture()
    key = uuid4().hex
    first = send(client, "legacy", images=[image], client_message_id=key).json()
    storage = service.storage
    legacy = storage.new_conversation_path("png")
    with session_factory() as session:
        row = session.scalars(select(ConversationMessageAttachment)).one()
        storage.resolve(row.file_path).rename(storage.resolve(legacy))
        row.file_path = legacy
        session.commit()
    reopened, new_fake, _ = setup(session_factory, tmp_path)
    for fields in ({}, {"images": [image]}):
        result = send(reopened, "legacy", client_message_id=key, **fields).json()
        assert result["assistant_message_id"] == first["assistant_message_id"]
    assert len(fake.requests) == 1 and not new_fake.requests
    with session_factory() as session:
        assert session.scalars(select(ConversationMessageAttachment)).one().file_path == legacy
    assert storage.resolve(legacy).read_bytes() == base64.b64decode(image["data_base64"])
