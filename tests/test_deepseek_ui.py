"""用临时数据库和假 Provider 检查 DeepSeek 页面状态与失败重试。"""

from streamlit.testing.v1 import AppTest

from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.types import StudyOSAIAnswer
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _page(*services):
    from studyos.ui.ai_page import render_ai_page
    render_ai_page(*services)


def _services(session_factory):
    return (CourseService(session_factory), KnowledgePointService(session_factory),
            ProblemService(session_factory), MistakeService(session_factory))


def test_deepseek_missing_key_status_does_not_use_openai_key(session_factory, monkeypatch):
    monkeypatch.setenv("STUDYOS_AI_PROVIDER", "deepseek")
    monkeypatch.setenv("STUDYOS_AI_MODEL", "deepseek-flash")
    monkeypatch.setenv("OPENAI_API_KEY", "other-provider-key")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    app = AppTest.from_function(_page, args=_services(session_factory)).run()
    assert not app.exception
    assert any("DeepSeek API Key 尚未配置" in item.value for item in app.warning)
    captions = "\n".join(item.value for item in app.caption)
    assert "AI Provider：DeepSeek" in captions
    assert "API Key：未配置" in captions
    assert "Model：deepseek-flash" in captions
    assert "other-provider-key" not in captions


def test_deepseek_missing_model_status(session_factory, monkeypatch):
    monkeypatch.setenv("STUDYOS_AI_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-only-key")
    monkeypatch.delenv("STUDYOS_AI_MODEL", raising=False)
    app = AppTest.from_function(_page, args=_services(session_factory)).run()
    assert not app.exception
    assert any("AI 模型尚未配置" in item.value for item in app.warning)
    captions = "\n".join(item.value for item in app.caption)
    assert "API Key：已配置" in captions and "Model：未配置" in captions
    assert "test-only-key" not in captions


def test_failed_course_question_can_retry_without_losing_scope_or_history(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    fake = FakeAIProvider(error="timeout", structured=StudyOSAIAnswer(
        answer="复习独立源置零。", evidence_keys=[f"COURSE:{course.id}"],
        limitations=[]))
    app = AppTest.from_function(_page, args=services)
    app.session_state["ai_provider"] = fake
    app.session_state["ai_scope"] = f"course:{course.id}"
    app.run()
    app.chat_input[0].set_value("接下来学什么？")
    app.run()
    assert not app.exception
    assert any("超时" in item.value for item in app.error)
    assert app.session_state[f"ai_pending_question_course:{course.id}"] == "接下来学什么？"
    assert app.session_state[f"ai_history_course:{course.id}"] == []
    fake.error = None
    app.run()
    app.button(key=f"ai_retry_course:{course.id}").click()
    app.run()
    assert not app.exception
    assert app.session_state["ai_scope"] == f"course:{course.id}"
    assert len(fake.requests) == 2
    assert fake.requests[0].prompt == fake.requests[1].prompt == "接下来学什么？"
    assert len(app.session_state[f"ai_history_course:{course.id}"]) == 2
    assert f"ai_pending_question_course:{course.id}" not in app.session_state
