"""旧数据库只扩展 Schema 的迁移测试。"""

import sqlite3

from sqlalchemy import inspect

from scripts.migrate_problem_attachments import migrate, table_counts
from studyos.database.base import Base
from studyos.database.models import Course, KnowledgePoint, Mistake, Problem, StudySession
from studyos.database.session import create_session_factory, create_sqlite_engine


def test_migration_backs_up_preserves_data_and_is_idempotent(tmp_path, capsys):
    database_path = tmp_path / "old.db"
    engine = create_sqlite_engine(database_path)
    Base.metadata.create_all(engine, tables=[
        Course.__table__, KnowledgePoint.__table__, Problem.__table__,
        Mistake.__table__, StudySession.__table__,
    ])
    factory = create_session_factory(engine)
    with factory() as session:
        course = Course(name="电路基础")
        session.add(course)
        session.flush()
        point = KnowledgePoint(course_id=course.id, name="叠加定理")
        session.add(point)
        session.flush()
        problem = Problem(course_id=course.id, knowledge_point_id=point.id,
                          question="旧题")
        session.add(problem)
        session.flush()
        session.add(Mistake(problem_id=problem.id))
        session.commit()
    engine.dispose()

    before = table_counts(database_path)
    backup = migrate(database_path)
    assert backup is not None and backup.exists()
    assert table_counts(database_path) == before
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM problem_attachments").fetchone()[0] == 0
    with sqlite3.connect(backup) as connection:
        assert "problem_attachments" not in {
            row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert connection.execute("SELECT question FROM problems").fetchone()[0] == "旧题"
    assert migrate(database_path) is None
    assert "already applied" in capsys.readouterr().out
    migrated_engine = create_sqlite_engine(database_path)
    assert inspect(migrated_engine).has_table("problem_attachments")
    migrated_engine.dispose()
