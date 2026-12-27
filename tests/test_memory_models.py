"""Learner Memory 新表约束及迁移安全测试。"""

import sqlite3
from datetime import datetime, timezone

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from scripts.migrate_learner_memory import BUSINESS_TABLES, migrate, table_counts
from studyos.core.exceptions import CourseHasDependenciesError
from studyos.database.models import (
    CourseMemory, KnowledgePointMemory, LearnerProfile, LearningEpisode,
)
from studyos.database.session import create_sqlite_engine, init_database
from studyos.services.course_service import CourseService
from studyos.services.knowledge_point_service import KnowledgePointService
from studyos.services.memory_service import MemoryService


def test_new_tables_singleton_unique_external_id_and_timestamps(session_factory):
    courses = CourseService(session_factory)
    points = KnowledgePointService(session_factory)
    course = courses.create_course("电路基础")
    point = points.create_knowledge_point(course.id, "叠加定理")
    with session_factory() as session:
        session.add_all([LearnerProfile(id=1), CourseMemory(course_id=course.id),
                         KnowledgePointMemory(knowledge_point_id=point.id),
                         LearningEpisode(course_id=course.id, occurred_at=datetime.now(timezone.utc),
                                         title="事件", summary="摘要", source="manual",
                                         external_id="memory-test-001")])
        session.commit()
        assert session.get(LearnerProfile, 1).created_at is not None
        assert session.scalar(select(LearningEpisode)).updated_at is not None
    for duplicate in (LearnerProfile(id=2), CourseMemory(course_id=course.id),
                      KnowledgePointMemory(knowledge_point_id=point.id),
                      LearningEpisode(course_id=course.id, occurred_at=datetime.now(timezone.utc),
                                      title="重复", summary="摘要", source="manual",
                                      external_id="memory-test-001")):
        with pytest.raises(IntegrityError), session_factory() as session:
            session.add(duplicate)
            session.commit()


def test_course_memory_cascades_only_after_successful_course_delete(session_factory):
    courses = CourseService(session_factory)
    memory = MemoryService(session_factory)
    course = courses.create_course("可删除课程")
    memory.upsert_course_memory(course.id, summary="临时记忆")
    assert courses.delete_course(course.id)
    assert memory.get_course_memory(course.id) is None

    protected = courses.create_course("有知识点的课程")
    KnowledgePointService(session_factory).create_knowledge_point(protected.id, "已有知识点")
    memory.upsert_course_memory(protected.id, summary="必须保留的记忆")
    with pytest.raises(CourseHasDependenciesError):
        courses.delete_course(protected.id)
    assert courses.get_course(protected.id) is not None
    assert memory.get_course_memory(protected.id).summary == "必须保留的记忆"


def test_migration_backs_up_and_preserves_existing_counts(tmp_path):
    database_path = tmp_path / "formal-shape.db"
    engine = create_sqlite_engine(database_path)
    init_database(engine)
    engine.dispose()
    with sqlite3.connect(database_path) as connection:
        for table in ("learning_episodes", "knowledge_point_memories",
                      "course_memories", "learner_profiles"):
            connection.execute(f'DROP TABLE "{table}"')
    before = table_counts(database_path, BUSINESS_TABLES)
    backup = migrate(database_path, tmp_path / "backups")
    assert backup and backup.is_file()
    assert table_counts(backup, BUSINESS_TABLES) == before
    assert table_counts(database_path, BUSINESS_TABLES) == before
    engine = create_sqlite_engine(database_path)
    try:
        assert set(inspect(engine).get_table_names()) >= {
            "learner_profiles", "course_memories", "knowledge_point_memories", "learning_episodes"}
    finally:
        engine.dispose()
    assert migrate(database_path, tmp_path / "backups") is None
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1
