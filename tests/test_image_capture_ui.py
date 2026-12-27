"""快速图片录题与题库附件的 Streamlit 交互测试。"""

import streamlit as st
from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.storage.attachment_storage import AttachmentStorage
from tests.test_problem_attachment_service import upload
from tests.test_problem_ui import _button, main_test_app
from tests.test_course_workspace_ui import open_page


class FakeFile:
    """只提供 UploadedFile 被界面使用的字段。"""

    def __init__(self, item):
        self.name = item.filename
        self.type = item.content_type
        self._data = item.data

    def getvalue(self):
        return self._data


def start_app(session_factory, tmp_path):
    storage = AttachmentStorage(tmp_path / "attachments")
    services = (
        CourseService(session_factory), KnowledgePointService(session_factory),
        ProblemService(session_factory, storage), MistakeService(session_factory),
    )
    course = services[0].create_course("电路基础")
    app = AppTest.from_function(main_test_app, args=services).run()
    open_page(app, "快速录题")
    return app, services, course


def use_uploads(monkeypatch, initial):
    """以真实图片字节模拟浏览器上传，同时保留会话回调读取路径。"""

    def fake_uploader(label, **kwargs):
        key = kwargs["key"]
        files = [FakeFile(item) for item in initial] if key.endswith("_0") else []
        st.session_state[key] = files
        return files

    monkeypatch.setattr(st, "file_uploader", fake_uploader)


def watch_images(monkeypatch):
    displayed = []
    original = st.image

    def spy(*args, **kwargs):
        displayed.append(kwargs.get("caption"))
        return original(*args, **kwargs)

    monkeypatch.setattr(st, "image", spy)
    return displayed


def test_image_only_preview_save_and_continue(session_factory, tmp_path, monkeypatch):
    use_uploads(monkeypatch, [upload("PNG", "电路截图.png"), upload("JPEG", "补充.jpg")])
    displayed = watch_images(monkeypatch)
    app, services, course = start_app(session_factory, tmp_path)
    assert displayed[:2] == ["电路截图.png", "补充.jpg"]
    _button(app, "保存并继续录入").click().run()
    problem = services[2].list_problems(course_id=course.id)[0]
    assert problem.question == "图片题目 · 电路截图"
    assert len(problem.attachments) == 2
    assert app.text_area(key="quick_question").value == ""
    assert app.session_state["quick_upload_version"] == 1
    assert app.session_state["quick_images_1"] == []
    assert not app.exception and not app.error


def test_image_with_text_and_mistake_handoff(session_factory, tmp_path, monkeypatch):
    use_uploads(monkeypatch, [upload()])
    displayed = watch_images(monkeypatch)
    app, services, _ = start_app(session_factory, tmp_path)
    app.text_area(key="quick_question").set_value("求电流 I")
    _button(app, "保存并加入错题本").click().run()
    problem = services[2].list_problems()[0]
    assert problem.question == "求电流 I"
    assert len(problem.attachments) == 1
    assert services[3].list_mistakes() == []
    assert app.session_state["main_navigation"] == "错题"
    assert len(displayed) >= 1
    shown_before = len(displayed)
    _button(app, "保存到错题本").click().run()
    assert len(services[3].list_mistakes()) == 1
    assert len(displayed) > shown_before


def test_invalid_upload_shows_error_and_no_problem(session_factory, tmp_path, monkeypatch):
    from studyos.services.problem_attachment_service import ImageUpload

    use_uploads(monkeypatch, [ImageUpload("坏.png", "image/png", b"bad")])
    app, services, _ = start_app(session_factory, tmp_path)
    _button(app, "保存并继续录入").click().run()
    assert services[2].list_problems() == []
    assert any("坏.png" in error.value for error in app.error)


def test_existing_problem_can_add_and_remove_image(session_factory, tmp_path, monkeypatch):
    app, services, course = start_app(session_factory, tmp_path)
    problem = services[2].create_problem(course.id, "原有文字题")
    displayed = watch_images(monkeypatch)

    def fake_uploader(label, **kwargs):
        files = [FakeFile(upload("PNG", "一.png")), FakeFile(upload("WEBP", "二.webp"))]
        st.session_state[kwargs["key"]] = files
        return files

    monkeypatch.setattr(st, "file_uploader", fake_uploader)
    open_page(app, "题库")
    app.button(key=f"problem_open_all_{problem.id}").click().run()
    _button(app, "保存新图片").click().run()
    assert len(services[2].get_problem(problem.id).attachments) == 2
    app.run()
    assert len(displayed) >= 2
    app.checkbox(key=f"problem_attachment_confirm_{services[2].get_problem(problem.id).attachments[0].id}").check().run()
    app.button(key=f"problem_attachment_delete_{services[2].get_problem(problem.id).attachments[0].id}").click().run()
    assert [item.original_filename for item in services[2].get_problem(problem.id).attachments] == ["二.webp"]
    shown_before = len(displayed)
    app.sidebar.button(key=f"nav_course_{course.id}").click().run()
    app.button(key=f"problem_open_{course.id}_{problem.id}").click().run()
    assert len(displayed) > shown_before
    assert not app.exception
