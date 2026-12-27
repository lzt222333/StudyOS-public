"""使用临时 SQLite 与假 Provider 验证 AI 页面交互。"""

from streamlit.testing.v1 import AppTest

from studyos.ai.fake_provider import FakeAIProvider
from studyos.ai.proposals import MistakeDiagnosisProposal, ProblemOrganizationProposal
from studyos.ai.types import StudyOSAIAnswer
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService


def _services(session_factory):
    return (CourseService(session_factory), KnowledgePointService(session_factory),
            ProblemService(session_factory), MistakeService(session_factory))


def _page(*services):
    from studyos.ui.ai_page import render_ai_page
    render_ai_page(*services)


def _problem(problem_id, service):
    from studyos.ui.ai_page import render_problem_ai
    render_problem_ai(problem_id, service)


def _mistake(mistake_id, service):
    from studyos.ui.ai_page import render_mistake_ai
    render_mistake_ai(mistake_id, service)


def test_ai_unconfigured_page_does_not_fail(session_factory, monkeypatch):
    monkeypatch.setenv("STUDYOS_AI_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("STUDYOS_AI_MODEL", raising=False)
    app = AppTest.from_function(_page, args=_services(session_factory)).run()
    assert not app.exception
    assert any("AI 尚未配置" in item.value for item in app.warning)


def test_global_course_history_evidence_and_clear(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    fake = FakeAIProvider(structured=StudyOSAIAnswer(
        answer="课程还缺少题目。", evidence_keys=[f"COURSE:{course.id}", "KP:999"],
        limitations=[]))
    app = AppTest.from_function(_page, args=services)
    app.session_state["ai_provider"] = fake
    app = app.run()
    assert not app.exception
    app.chat_input[0].set_value("我该学什么？")
    app = app.run()
    assert fake.requests[-1].context.scope == "global"
    assert "课程还缺少题目。" in [item.value for item in app.markdown]
    assert not any("KP:999" in item.value for item in app.markdown)
    app.session_state["ai_scope"] = f"course:{course.id}"
    app = app.run()
    assert app.selectbox(key="ai_scope").value == f"course:{course.id}"
    app.button(key="ai_quick_0").click()
    app = app.run()
    assert fake.requests[-1].context.scope == f"course:{course.id}"
    assert len(fake.requests) == 2
    app.button(key="ai_clear_chat").click()
    app = app.run()
    assert not app.session_state[f"ai_history_course:{course.id}"]


def test_problem_preview_cancel_then_apply(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    problem = services[2].create_problem(course.id, "求开路电压")
    fake = FakeAIProvider(structured=ProblemOrganizationProposal(
        summary="等效电路题", suggested_chapter="线性电路", suggested_difficulty=4,
        suggested_primary_knowledge_point_id=None, suggested_new_primary_knowledge_point=None,
        related_concepts=[], rationale=[], uncertainties=[]))
    app = AppTest.from_function(_problem, args=(problem.id, services[2]))
    app.session_state["ai_provider"] = fake
    app = app.run()
    app.button(key=f"ai_organize_{problem.id}").click()
    app = app.run()
    assert not app.exception
    assert services[2].get_problem(problem.id).chapter is None
    app.button(key=f"ai_problem_cancel_{problem.id}").click()
    app = app.run()
    assert services[2].get_problem(problem.id).chapter is None
    app.button(key=f"ai_organize_{problem.id}").click()
    app = app.run()
    next(button for button in app.button if button.label == "应用选择的建议").click()
    app = app.run()
    assert not app.exception
    assert services[2].get_problem(problem.id).chapter == "线性电路"
    assert services[2].get_problem(problem.id).difficulty == 4


def test_mistake_preview_cancel_then_apply(session_factory):
    services = _services(session_factory)
    course = services[0].create_course("电路基础")
    problem = services[2].create_problem(course.id, "使用叠加定理")
    mistake = services[3].create_mistake(problem.id, my_answer="错误解")
    fake = FakeAIProvider(structured=MistakeDiagnosisProposal(
        diagnosis="可能遗漏电源", suggested_mistake_type="建模错误",
        suggested_mistake_reason="遗漏独立源", related_concepts=[], next_steps=["重新列式"],
        evidence_keys=[], uncertainties=[]))
    app = AppTest.from_function(_mistake, args=(mistake.id, services[3]))
    app.session_state["ai_provider"] = fake
    app = app.run()
    app.button(key=f"ai_diagnose_{mistake.id}").click()
    app = app.run()
    assert not app.exception
    assert services[3].get_mistake(mistake.id).mistake_type is None
    app.button(key=f"ai_mistake_cancel_{mistake.id}").click()
    app = app.run()
    app.button(key=f"ai_diagnose_{mistake.id}").click()
    app = app.run()
    next(button for button in app.button if button.label == "应用选择的建议").click()
    app = app.run()
    updated = services[3].get_mistake(mistake.id)
    assert not app.exception
    assert updated.mistake_type == "建模错误" and updated.mistake_reason == "遗漏独立源"
    assert updated.review_count == 0 and updated.resolved is False
