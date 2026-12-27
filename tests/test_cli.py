"""StudyOS 课程命令行测试。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.cli import main
from studyos.services.course_service import CourseService


def test_course_add_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(
        [
            "course",
            "add",
            "--name",
            "电路基础",
            "--teacher",
            "李老师",
            "--language",
            "ru",
        ],
        session_factory,
    )

    output = capsys.readouterr().out
    courses = CourseService(session_factory).list_courses()
    assert exit_code == 0
    assert "Course created" in output
    assert [(course.name, course.teacher, course.language) for course in courses] == [
        ("电路基础", "李老师", "ru")
    ]


def test_course_list_command_when_empty(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["course", "list"], session_factory) == 0
    assert capsys.readouterr().out.strip() == "No courses found."


def test_course_list_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    CourseService(session_factory).create_course(
        "电路基础", teacher="王老师", semester="2026-Fall"
    )

    assert main(["course", "list"], session_factory) == 0
    output = capsys.readouterr().out
    assert "ID\t课程名\t语言\t学期\t教师" in output
    assert "电路基础\tzh\t2026-Fall\t王老师" in output


def test_course_show_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    course = CourseService(session_factory).create_course(
        "Python", code="CS101", language="en"
    )

    assert main(["course", "show", str(course.id)], session_factory) == 0
    output = capsys.readouterr().out
    assert f"ID: {course.id}" in output
    assert "Name: Python" in output
    assert "Code: CS101" in output
    assert "Language: en" in output
    assert "Created:" in output
    assert "Updated:" in output


def test_course_show_command_reports_missing_course(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["course", "show", "9999"], session_factory) != 0
    assert "Course 9999 not found" in capsys.readouterr().err


def test_course_update_requires_fields(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    course = CourseService(session_factory).create_course("概率论")

    assert main(["course", "update", str(course.id)], session_factory) != 0
    assert "No course fields" in capsys.readouterr().err


def test_course_update_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("概率论")

    assert (
        main(
            ["course", "update", str(course.id), "--language", "ru"],
            session_factory,
        )
        == 0
    )
    capsys.readouterr()
    updated = service.get_course(course.id)
    assert updated is not None
    assert updated.language == "ru"


def test_course_delete_command_can_skip_confirmation(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("待删除课程")

    assert main(["course", "delete", str(course.id), "--yes"], session_factory) == 0
    assert capsys.readouterr().out.strip() == "Course deleted."
    assert service.get_course(course.id) is None


def test_course_delete_command_requires_confirmation(
    session_factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = CourseService(session_factory)
    course = service.create_course("保留课程")
    monkeypatch.setattr("builtins.input", lambda _: "n")

    assert main(["course", "delete", str(course.id)], session_factory) == 0
    assert capsys.readouterr().out.strip() == "Deletion cancelled."
    assert service.get_course(course.id) is not None
