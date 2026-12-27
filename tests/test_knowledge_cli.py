"""StudyOS 知识点命令行测试。"""

import pytest
from sqlalchemy.orm import Session, sessionmaker

from studyos.cli import main
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService


def create_course(session_factory: sessionmaker[Session]) -> int:
    """创建 CLI 测试课程并返回 ID。"""

    return CourseService(session_factory).create_course("电路基础").id


def test_knowledge_add_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    course_id = create_course(session_factory)
    exit_code = main(
        [
            "knowledge",
            "add",
            "--course",
            str(course_id),
            "--name",
            "叠加定理",
            "--chapter",
            "第三章",
            "--importance",
            "5",
        ],
        session_factory,
    )

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "Knowledge point created." in output
    assert "Name: 叠加定理" in output
    assert "Course: 电路基础" in output


def test_knowledge_list_command_with_filters(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    course_id = create_course(session_factory)
    service = KnowledgePointService(session_factory)
    service.create_knowledge_point(course_id, "叠加定理", chapter="第三章")
    service.create_knowledge_point(course_id, "节点电压法", chapter="第二章")

    assert (
        main(
            [
                "knowledge",
                "list",
                "--course",
                str(course_id),
                "--chapter",
                "第三章",
            ],
            session_factory,
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "ID\tCourse\tChapter\tName\tImportance\tMastery" in output
    assert "电路基础\t第三章\t叠加定理\t3\t0" in output
    assert "节点电压法" not in output


def test_knowledge_show_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    point = KnowledgePointService(session_factory).create_knowledge_point(
        create_course(session_factory), "叠加定理", chapter="第三章"
    )

    assert main(["knowledge", "show", str(point.id)], session_factory) == 0
    output = capsys.readouterr().out
    assert "Course: 电路基础" in output
    assert "Name: 叠加定理" in output
    assert "Last Review: -" in output


def test_knowledge_update_command(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    service = KnowledgePointService(session_factory)
    point = service.create_knowledge_point(create_course(session_factory), "叠加定理")

    assert (
        main(
            ["knowledge", "update", str(point.id), "--mastery", "60"],
            session_factory,
        )
        == 0
    )
    assert "Knowledge point updated" in capsys.readouterr().out
    updated = service.get_knowledge_point(point.id)
    assert updated is not None
    assert updated.mastery == 60


def test_knowledge_command_reports_validation_error(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    course_id = create_course(session_factory)
    exit_code = main(
        [
            "knowledge",
            "add",
            "--course",
            str(course_id),
            "--name",
            "叠加定理",
            "--importance",
            "6",
        ],
        session_factory,
    )
    assert exit_code != 0
    assert "Importance must be between 1 and 5" in capsys.readouterr().err


def test_knowledge_command_reports_missing_course(
    session_factory: sessionmaker[Session], capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(
        ["knowledge", "add", "--course", "9999", "--name", "叠加定理"],
        session_factory,
    )
    assert exit_code != 0
    assert "Course 9999 not found" in capsys.readouterr().err


def test_knowledge_delete_command_requires_confirmation(
    session_factory: sessionmaker[Session],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = KnowledgePointService(session_factory)
    point = service.create_knowledge_point(create_course(session_factory), "保留知识点")
    monkeypatch.setattr("builtins.input", lambda _: "n")

    assert main(["knowledge", "delete", str(point.id)], session_factory) == 0
    assert capsys.readouterr().out.strip() == "Deletion cancelled."
    assert service.get_knowledge_point(point.id) is not None
