"""临时数据库上的聊天导入页面交互测试。"""

import pytest
from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.ui.chat_import_page import normalize_question_exact
from tests.test_problem_ui import _button, main_test_app
from tests.test_course_workspace_ui import open_page


THREE_PAIRS = (
    "User:\n为什么概率为 0 仍可能发生？\nAssistant:\n连续型概率空间中单点概率为 0。\n"
    "User:\n好的\nAssistant:\n不客气\n"
    "User:\n电流源置零怎么处理？\nAssistant:\n理想独立电流源置零时开路。"
)


def test_duplicate_normalization_keeps_internal_indentation():
    assert normalize_question_exact("  题目  \r\n    print(x)  \r\n") == "题目\n    print(x)"


@pytest.fixture
def chat_app(session_factory):
    services = (
        CourseService(session_factory), KnowledgePointService(session_factory),
        ProblemService(session_factory), MistakeService(session_factory),
    )
    course = services[0].create_course("电路基础")
    other = services[0].create_course("概率论")
    point = services[1].create_knowledge_point(course.id, "独立源置零")
    app = AppTest.from_function(main_test_app, args=services).run()
    assert app.sidebar.button(key="nav_chat_import").label == "AI 聊天导入"
    open_page(app, "聊天记录导入")
    app.selectbox(key="chat_import_course_id").set_value(course.id).run()
    return app, services, course, other, point


def parse(app, text):
    app.text_area(key="chat_import_text").set_value(text).run()
    _button(app, "解析聊天记录").click().run()
    return app


def test_three_candidates_cancel_chitchat_and_import_two(chat_app):
    app, services, course, _, point = chat_app
    app.selectbox(key="chat_import_knowledge_id").set_value(point.id).run()
    assert services[2].list_problems() == []
    parse(app, THREE_PAIRS)
    assert len([item for item in app.expander if item.label.startswith("候选 ")]) == 3
    assert "候选问答：3" in str([item.value for item in app.caption])
    app.checkbox(key=f"chat_import_include_1_{course.id}_1").uncheck().run()
    _button(app, "导入选中的内容").click().run()
    problems = services[2].list_problems(course_id=course.id)
    assert len(problems) == 2
    assert {problem.question for problem in problems} == {
        "为什么概率为 0 仍可能发生？", "电流源置零怎么处理？"
    }
    assert all(problem.knowledge_point_id == point.id for problem in problems)
    assert all(problem.source == "AI 聊天记录" for problem in problems)
    assert "连续型概率空间中" in problems[0].answer
    assert app.session_state.get("chat_import_preview") is None
    app.run()
    assert len(services[2].list_problems()) == 2
    _button(app, "查看题库").click().run()
    assert app.selectbox(key="problem_filter_course_all").value == course.id
    assert {button.key for button in app.button
            if button.key and button.key.startswith("problem_open_all_")} == {
                f"problem_open_all_{problem.id}" for problem in problems
            }
    open_page(app, "聊天记录导入")
    assert app.session_state.get("chat_import_preview") is None
    assert any("成功 2；跳过 1；失败 0" in item.value for item in app.success)
    assert not app.exception


def test_course_context_and_empty_knowledge_course(chat_app):
    app, services, course, other, _ = chat_app
    app.sidebar.button(key=f"nav_course_{other.id}").click().run()
    app.sidebar.button(key="nav_add_content").click().run()
    app.button(key="capture_chat").click().run()
    assert app.selectbox(key="chat_import_course_id").value == other.id
    assert app.selectbox(key="chat_import_knowledge_id").value is None
    assert app.selectbox(key="chat_import_knowledge_id").disabled
    parse(app, "You said:\nЧто такое Ω?\nChatGPT said:\nЭто символ сопротивления.")
    _button(app, "导入选中的内容").click().run()
    problem = services[2].list_problems(course_id=other.id)[0]
    assert problem.knowledge_point_id is None
    assert problem.question == "Что такое Ω?"
    assert problem.answer == "Это символ сопротивления."
    assert services[2].list_problems(course_id=course.id) == []


def test_edit_candidate_without_rewriting_source_and_empty_question_blocked(chat_app):
    app, services, _, _, _ = chat_app
    original = "User:\n好的，那下一步呢\nAssistant:\n先把电流源开路。"
    parse(app, original)
    app.text_area(key="chat_import_question_1_0").set_value("独立电流源置零时怎样处理？").run()
    app.text_area(key="chat_import_answer_1_0").set_value("开路。").run()
    assert app.text_area(key="chat_import_text").value == original
    _button(app, "导入选中的内容").click().run()
    problem = services[2].list_problems()[0]
    assert problem.question == "独立电流源置零时怎样处理？"
    assert problem.answer == "开路。"

    parse(app, original)
    app.text_area(key="chat_import_question_2_0").set_value("").run()
    assert any("题目不能为空" in item.value for item in app.error)
    _button(app, "导入选中的内容").click().run()
    assert len(services[2].list_problems()) == 1
    assert any("题目不能为空" in item.value for item in app.error)


def test_source_edit_invalidates_preview_and_preserves_after_page_change(chat_app):
    app, services, _, _, _ = chat_app
    parse(app, THREE_PAIRS)
    app.text_area(key="chat_import_question_1_0").set_value("修改过的概率题").run()
    open_page(app, "题库")
    open_page(app, "聊天记录导入")
    assert len([item for item in app.expander if item.label.startswith("候选 ")]) == 3
    assert app.text_area(key="chat_import_question_1_0").value == "修改过的概率题"
    app.text_area(key="chat_import_text").set_value(THREE_PAIRS + "\nUser:\n新问题").run()
    assert any("聊天内容已经改变" in item.value for item in app.error)
    assert not any(button.label == "导入选中的内容" for button in app.button)
    assert services[2].list_problems() == []


def test_duplicates_existing_and_within_batch_default_unselected(chat_app):
    app, services, course, _, _ = chat_app
    services[2].create_problem(course.id, "重复题")
    parse(app, "User:\n重复题\nAssistant:\n一\nUser:\n新题\nAssistant:\n二\nUser:\n新题\nAssistant:\n三")
    assert not app.checkbox(key=f"chat_import_include_1_{course.id}_0").value
    assert app.checkbox(key=f"chat_import_include_1_{course.id}_1").value
    assert not app.checkbox(key=f"chat_import_include_1_{course.id}_2").value
    assert any("可能重复" in item.value for item in app.warning)
    assert any("批次内重复" in item.value for item in app.warning)
    app.checkbox(key=f"chat_import_include_1_{course.id}_0").check().run()
    _button(app, "导入选中的内容").click().run()
    assert len(services[2].list_problems(course_id=course.id)) == 3


def test_switch_course_resets_incompatible_knowledge(chat_app):
    app, _, course, other, point = chat_app
    app.selectbox(key="chat_import_knowledge_id").set_value(point.id).run()
    parse(app, "User:\n题目\nAssistant:\n答案")
    app.selectbox(key="chat_import_course_id").set_value(other.id).run()
    assert app.selectbox(key="chat_import_knowledge_id").value is None
    assert app.session_state.get("chat_import_preview") is not None
    assert app.text_area(key="chat_import_question_1_0").value == "题目"
    assert not app.exception


def test_select_none_and_no_role_error(chat_app):
    app, services, _, _, _ = chat_app
    parse(app, THREE_PAIRS)
    _button(app, "全不选").click().run()
    assert not any(checkbox.value for checkbox in app.checkbox if checkbox.label == "导入这一条")
    _button(app, "导入选中的内容").click().run()
    assert any("没有选中需要导入" in item.value for item in app.error)
    assert services[2].list_problems() == []
    parse(app, "这是一段没有角色的普通文章。")
    assert any("没有识别到支持的聊天角色标签" in item.value for item in app.error)
    assert services[2].list_problems() == []


def test_one_candidate_failure_does_not_block_others(chat_app, monkeypatch):
    app, services, _, _, _ = chat_app
    original = services[2].create_problem

    def create(**kwargs):
        if kwargs["question"] == "好的":
            raise RuntimeError("模拟单项失败")
        return original(**kwargs)

    monkeypatch.setattr(services[2], "create_problem", create)
    parse(app, THREE_PAIRS)
    _button(app, "导入选中的内容").click().run()
    assert len(services[2].list_problems()) == 2
    assert any("成功 2；跳过 0；失败 1" in item.value for item in app.success)
    assert app.session_state.get("chat_import_preview") is None
    assert not app.exception


def test_public_metadata_and_quick_capture_link(chat_app):
    app, services, course, _, point = chat_app
    app.sidebar.button(key="nav_add_content").click().run()
    app.selectbox(key="capture_target_course").set_value(course.id).run()
    app.button(key="capture_chat").click().run()
    assert app.selectbox(key="chat_import_course_id").value == course.id
    app.selectbox(key="chat_import_knowledge_id").set_value(point.id).run()
    app.text_input(key="chat_import_chapter").set_value("第三章").run()
    app.selectbox(key="chat_import_difficulty").set_value(4).run()
    app.text_input(key="chat_import_source").set_value("本地 AI 对话").run()
    parse(app, "User:\n怎样置零？\nAssistant:\n开路。")
    _button(app, "导入选中的内容").click().run()
    problem = services[2].list_problems(course_id=course.id)[0]
    assert (problem.knowledge_point_id, problem.chapter, problem.difficulty,
            problem.source) == (point.id, "第三章", 4, "本地 AI 对话")


def test_unpaired_user_imports_with_empty_answer(chat_app):
    app, services, course, _, _ = chat_app
    parse(app, "User:\n这道题尚无 AI 回答")
    _button(app, "导入选中的内容").click().run()
    problem = services[2].list_problems(course_id=course.id)[0]
    assert problem.question == "这道题尚无 AI 回答"
    assert problem.answer is None
