"""StudyOS 命令行入口。"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import datetime
import sys

from studyos.core.exceptions import (
    CourseNotFoundError,
    KnowledgePointNotFoundError,
    StudyOSError,
)
from studyos.database.session import SessionLocal
from studyos.services.course_service import CourseService, SessionFactory
from studyos.services.knowledge_point_service import KnowledgePointService


COURSE_FIELDS = ("name", "code", "teacher", "language", "semester", "description")
KNOWLEDGE_POINT_FIELDS = ("name", "chapter", "description", "importance", "mastery")


def _display(value: object | None) -> str:
    """将空值转换为适合终端显示的占位符。"""

    if value is None:
        return "-"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return str(value)


def _handle_course_add(args: argparse.Namespace, service: CourseService) -> int:
    course = service.create_course(
        name=args.name,
        code=args.code,
        teacher=args.teacher,
        language=args.language,
        semester=args.semester,
        description=args.description,
    )
    print(f"Course created: {course.id} - {course.name}")
    return 0


def _handle_course_list(_: argparse.Namespace, service: CourseService) -> int:
    courses = service.list_courses()
    if not courses:
        print("No courses found.")
        return 0

    print("ID\t课程名\t语言\t学期\t教师")
    for course in courses:
        print(
            f"{course.id}\t{course.name}\t{course.language}\t"
            f"{_display(course.semester)}\t{_display(course.teacher)}"
        )
    return 0


def _handle_course_show(args: argparse.Namespace, service: CourseService) -> int:
    course = service.get_course(args.course_id)
    if course is None:
        raise CourseNotFoundError(args.course_id)

    rows = (
        ("ID", course.id),
        ("Name", course.name),
        ("Code", course.code),
        ("Teacher", course.teacher),
        ("Language", course.language),
        ("Semester", course.semester),
        ("Description", course.description),
        ("Created", course.created_at),
        ("Updated", course.updated_at),
    )
    for label, value in rows:
        print(f"{label}: {_display(value)}")
    return 0


def _handle_course_update(args: argparse.Namespace, service: CourseService) -> int:
    updates = {
        field_name: getattr(args, field_name)
        for field_name in COURSE_FIELDS
        if hasattr(args, field_name)
    }
    course = service.update_course(args.course_id, **updates)
    print(f"Course updated: {course.id} - {course.name}")
    return 0


def _handle_course_delete(args: argparse.Namespace, service: CourseService) -> int:
    course = service.get_course(args.course_id)
    if course is None:
        raise CourseNotFoundError(args.course_id)

    if not args.yes:
        answer = input(f"Delete course '{course.name}'? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Deletion cancelled.")
            return 0

    if not service.delete_course(args.course_id):
        raise CourseNotFoundError(args.course_id)
    print("Course deleted.")
    return 0


def _handle_knowledge_add(
    args: argparse.Namespace, service: KnowledgePointService
) -> int:
    knowledge_point = service.create_knowledge_point(
        course_id=args.course,
        name=args.name,
        chapter=args.chapter,
        description=args.description,
        importance=args.importance,
        mastery=args.mastery,
    )
    print("Knowledge point created.")
    print(f"ID: {knowledge_point.id}")
    print(f"Name: {knowledge_point.name}")
    print(f"Course: {knowledge_point.course.name}")
    return 0


def _handle_knowledge_list(
    args: argparse.Namespace, service: KnowledgePointService
) -> int:
    knowledge_points = service.list_knowledge_points(
        course_id=args.course,
        chapter=args.chapter,
    )
    if not knowledge_points:
        print("No knowledge points found.")
        return 0

    print("ID\tCourse\tChapter\tName\tImportance\tMastery")
    for knowledge_point in knowledge_points:
        print(
            f"{knowledge_point.id}\t{knowledge_point.course.name}\t"
            f"{_display(knowledge_point.chapter)}\t{knowledge_point.name}\t"
            f"{knowledge_point.importance}\t{knowledge_point.mastery}"
        )
    return 0


def _handle_knowledge_show(
    args: argparse.Namespace, service: KnowledgePointService
) -> int:
    knowledge_point = service.get_knowledge_point(args.knowledge_point_id)
    if knowledge_point is None:
        raise KnowledgePointNotFoundError(args.knowledge_point_id)

    rows = (
        ("ID", knowledge_point.id),
        ("Course", knowledge_point.course.name),
        ("Chapter", knowledge_point.chapter),
        ("Name", knowledge_point.name),
        ("Description", knowledge_point.description),
        ("Importance", knowledge_point.importance),
        ("Mastery", knowledge_point.mastery),
        ("Last Review", knowledge_point.last_review),
        ("Created", knowledge_point.created_at),
        ("Updated", knowledge_point.updated_at),
    )
    for label, value in rows:
        print(f"{label}: {_display(value)}")
    return 0


def _handle_knowledge_update(
    args: argparse.Namespace, service: KnowledgePointService
) -> int:
    updates = {
        field_name: getattr(args, field_name)
        for field_name in KNOWLEDGE_POINT_FIELDS
        if hasattr(args, field_name)
    }
    knowledge_point = service.update_knowledge_point(
        args.knowledge_point_id, **updates
    )
    print(f"Knowledge point updated: {knowledge_point.id} - {knowledge_point.name}")
    return 0


def _handle_knowledge_delete(
    args: argparse.Namespace, service: KnowledgePointService
) -> int:
    knowledge_point = service.get_knowledge_point(args.knowledge_point_id)
    if knowledge_point is None:
        raise KnowledgePointNotFoundError(args.knowledge_point_id)

    if not args.yes:
        answer = input(
            f"Delete knowledge point '{knowledge_point.name}'? [y/N] "
        ).strip().lower()
        if answer not in {"y", "yes"}:
            print("Deletion cancelled.")
            return 0

    if not service.delete_knowledge_point(args.knowledge_point_id):
        raise KnowledgePointNotFoundError(args.knowledge_point_id)
    print("Knowledge point deleted.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """创建 StudyOS CLI 参数解析器。"""

    parser = argparse.ArgumentParser(prog="studyos", description="StudyOS command line tools")
    resources = parser.add_subparsers(dest="resource", required=True)

    course_parser = resources.add_parser("course", help="Manage courses")
    course_commands = course_parser.add_subparsers(dest="course_command", required=True)

    add_parser = course_commands.add_parser("add", help="Add a course")
    add_parser.add_argument("--name", required=True)
    add_parser.add_argument("--code")
    add_parser.add_argument("--teacher")
    add_parser.add_argument("--language", default="zh")
    add_parser.add_argument("--semester")
    add_parser.add_argument("--description")
    add_parser.set_defaults(handler=_handle_course_add)

    list_parser = course_commands.add_parser("list", help="List courses")
    list_parser.set_defaults(handler=_handle_course_list)

    show_parser = course_commands.add_parser("show", help="Show a course")
    show_parser.add_argument("course_id", type=int)
    show_parser.set_defaults(handler=_handle_course_show)

    update_parser = course_commands.add_parser("update", help="Update a course")
    update_parser.add_argument("course_id", type=int)
    for field_name in COURSE_FIELDS:
        update_parser.add_argument(f"--{field_name}", default=argparse.SUPPRESS)
    update_parser.set_defaults(handler=_handle_course_update)

    delete_parser = course_commands.add_parser("delete", help="Delete a course")
    delete_parser.add_argument("course_id", type=int)
    delete_parser.add_argument("--yes", action="store_true", help="Skip confirmation")
    delete_parser.set_defaults(handler=_handle_course_delete)

    knowledge_parser = resources.add_parser("knowledge", help="Manage knowledge points")
    knowledge_commands = knowledge_parser.add_subparsers(
        dest="knowledge_command", required=True
    )

    knowledge_add_parser = knowledge_commands.add_parser(
        "add", help="Add a knowledge point"
    )
    knowledge_add_parser.add_argument("--course", required=True, type=int)
    knowledge_add_parser.add_argument("--name", required=True)
    knowledge_add_parser.add_argument("--chapter")
    knowledge_add_parser.add_argument("--description")
    knowledge_add_parser.add_argument("--importance", type=int, default=3)
    knowledge_add_parser.add_argument("--mastery", type=int, default=0)
    knowledge_add_parser.set_defaults(handler=_handle_knowledge_add)

    knowledge_list_parser = knowledge_commands.add_parser(
        "list", help="List knowledge points"
    )
    knowledge_list_parser.add_argument("--course", type=int)
    knowledge_list_parser.add_argument("--chapter")
    knowledge_list_parser.set_defaults(handler=_handle_knowledge_list)

    knowledge_show_parser = knowledge_commands.add_parser(
        "show", help="Show a knowledge point"
    )
    knowledge_show_parser.add_argument("knowledge_point_id", type=int)
    knowledge_show_parser.set_defaults(handler=_handle_knowledge_show)

    knowledge_update_parser = knowledge_commands.add_parser(
        "update", help="Update a knowledge point"
    )
    knowledge_update_parser.add_argument("knowledge_point_id", type=int)
    knowledge_update_parser.add_argument("--name", default=argparse.SUPPRESS)
    knowledge_update_parser.add_argument("--chapter", default=argparse.SUPPRESS)
    knowledge_update_parser.add_argument("--description", default=argparse.SUPPRESS)
    knowledge_update_parser.add_argument(
        "--importance", type=int, default=argparse.SUPPRESS
    )
    knowledge_update_parser.add_argument(
        "--mastery", type=int, default=argparse.SUPPRESS
    )
    knowledge_update_parser.set_defaults(handler=_handle_knowledge_update)

    knowledge_delete_parser = knowledge_commands.add_parser(
        "delete", help="Delete a knowledge point"
    )
    knowledge_delete_parser.add_argument("knowledge_point_id", type=int)
    knowledge_delete_parser.add_argument(
        "--yes", action="store_true", help="Skip confirmation"
    )
    knowledge_delete_parser.set_defaults(handler=_handle_knowledge_delete)

    return parser


def main(
    argv: Sequence[str] | None = None,
    session_factory: SessionFactory = SessionLocal,
) -> int:
    """解析命令并返回适合终端的退出码。"""

    args = build_parser().parse_args(argv)
    try:
        if args.resource == "course":
            service = CourseService(session_factory)
        else:
            service = KnowledgePointService(session_factory)
        return args.handler(args, service)
    except StudyOSError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
