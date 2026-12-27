"""私人访问密码门的纯函数和 Streamlit 流程测试。"""

from streamlit.testing.v1 import AppTest

from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.mistake_service import MistakeService
from studyos.services.problem_service import ProblemService
from studyos.ui import remote_auth
from studyos.ui.remote_auth import (
    PASSWORD_SETTING,
    make_password_record,
    verify_password,
)


def protected_main(course_service, point_service, problem_service, mistake_service):
    """测试真正的入口，不预设已登录状态。"""

    from studyos.ui.app import main

    main(course_service, point_service, problem_service, mistake_service)


def _start(session_factory):
    services = (
        CourseService(session_factory),
        KnowledgePointService(session_factory),
        ProblemService(session_factory),
        MistakeService(session_factory),
    )
    return AppTest.from_function(protected_main, args=services).run(), services


def test_password_record_uses_salted_hash_and_constant_time_verification():
    password = "大学学习的私人访问安全口令2026"
    first = make_password_record(password, salt=b"first-test-salt!")
    second = make_password_record(password, salt=b"other-test-salt!")
    assert first != second
    assert password not in first
    assert verify_password(password, first)
    assert not verify_password("错误的私人访问口令2026", first)
    assert not verify_password(password, "invalid")


def test_eight_character_password_is_allowed():
    password = "Ab3!中文78"
    record = make_password_record(password, salt=b"eight-char-salt!")
    assert verify_password(password, record)


def test_password_setup_saves_only_hash_in_temporary_file(tmp_path, monkeypatch):
    password = "仅用于临时测试的私人访问密码2026"
    secrets_path = tmp_path / ".streamlit" / "secrets.toml"
    monkeypatch.setattr(remote_auth, "SECRETS_PATH", secrets_path)
    remote_auth._save_record(make_password_record(password))
    saved = secrets_path.read_text(encoding="utf-8")
    assert password not in saved
    assert "STUDYOS_REMOTE_PASSWORD_HASH" in saved
    assert "pbkdf2_sha256$" in saved


def test_password_change_reloads_local_configuration(tmp_path, monkeypatch):
    secrets_path = tmp_path / ".streamlit" / "secrets.toml"
    monkeypatch.setattr(remote_auth, "SECRETS_PATH", secrets_path)
    monkeypatch.delenv(PASSWORD_SETTING)
    first = make_password_record("第一段仅供测试的访问密码2026", salt=b"first-test-salt!")
    second = make_password_record("第二段仅供测试的访问密码2026", salt=b"other-test-salt!")

    remote_auth._save_record(first)
    assert remote_auth.load_password_record() == first
    remote_auth._save_record(second)
    assert remote_auth.load_password_record() == second


def test_missing_password_configuration_locks_app(session_factory, monkeypatch):
    monkeypatch.setenv(PASSWORD_SETTING, "")
    app, _ = _start(session_factory)
    assert any("访问密码尚未" in item.value for item in app.error)
    assert not app.sidebar.button
    assert not app.exception


def test_unauthenticated_and_wrong_password_cannot_reach_learning_data(session_factory):
    app, services = _start(session_factory)
    services[0].create_course("私人课程")
    app.run()
    assert [item.label for item in app.button] == ["登录"]
    assert not app.sidebar.button
    assert not any("私人课程" in item.value for item in app.text)

    wrong = "incorrect-password-value"
    app.text_input[0].set_value(wrong)
    app = app.button[0].click().run()
    assert any("访问密码不正确" in item.value for item in app.error)
    assert not app.sidebar.button
    assert not any(wrong in item.value for item in app.text)
    assert not app.exception


def test_correct_password_persists_until_logout_or_rotation(session_factory, monkeypatch):
    app, _ = _start(session_factory)
    app.text_input[0].set_value("仅用于自动化测试的临时访问密码2026")
    app = app.button[0].click().run()
    assert app.sidebar.button(key="admin_nav_概览")
    assert not app.exception

    app.run()
    assert app.sidebar.button(key="admin_nav_概览")

    app = app.sidebar.button(key="studyos_remote_logout").click().run()
    assert [item.label for item in app.button] == ["登录"]
    assert not app.sidebar.button

    app.text_input[0].set_value("仅用于自动化测试的临时访问密码2026")
    app = app.button[0].click().run()
    assert app.sidebar.button(key="admin_nav_概览")
    monkeypatch.setenv(
        PASSWORD_SETTING,
        make_password_record("轮换后的另一段访问密码2026测试安全口令", salt=b"rotate-test-salt"),
    )
    app.run()
    assert [item.label for item in app.button] == ["登录"]
    assert not app.sidebar.button
    assert not app.exception
