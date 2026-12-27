"""备份正式 SQLite 后，只创建缺失的 Learner Memory 表。"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect

# 允许从项目根目录外直接运行迁移。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studyos.core.config import get_database_path
from studyos.database.models import (
    CourseMemory, KnowledgePointMemory, LearnerProfile, LearningEpisode,
)
from studyos.database.session import create_sqlite_engine


BUSINESS_TABLES = (
    "courses", "knowledge_points", "problems", "mistakes", "problem_attachments",
    "study_sessions",
)
MEMORY_TABLES = (
    LearnerProfile.__table__, CourseMemory.__table__,
    KnowledgePointMemory.__table__, LearningEpisode.__table__,
)


def table_counts(database_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    """只查询固定白名单表名，不拼接外部输入。"""
    with sqlite3.connect(database_path) as connection:
        return {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in tables
        }


def migrate(database_path: Path, backup_dir: Path | None = None) -> Path | None:
    """首次升级前备份；重复执行不建表也不改变已有记忆。"""
    database_path = database_path.expanduser().resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{database_path}")
    engine = create_sqlite_engine(database_path)
    try:
        existing = set(inspect(engine).get_table_names())
        missing_business = set(BUSINESS_TABLES) - existing
        if missing_business:
            raise RuntimeError(f"正式数据库缺少原有业务表：{sorted(missing_business)}")
        missing = [table for table in MEMORY_TABLES if table.name not in existing]
        before = table_counts(database_path, BUSINESS_TABLES)
        existing_memory = tuple(table.name for table in MEMORY_TABLES if table.name in existing)
        before_memory = table_counts(database_path, existing_memory)
        if not missing:
            print("already applied: learner memory")
            print(f"business: {before}")
            print(f"memory: {before_memory}")
            return None
        target_dir = (backup_dir or database_path.parent / "backups").expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        backup_path = target_dir / (
            "studyos-before-learner-memory-"
            + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".db"
        )
        with sqlite3.connect(database_path) as source, sqlite3.connect(backup_path) as backup:
            source.backup(backup)
        print(f"backup: {backup_path}")
        for table in missing:
            table.create(bind=engine, checkfirst=True)
        after = table_counts(database_path, BUSINESS_TABLES)
        after_memory = table_counts(database_path, tuple(table.name for table in MEMORY_TABLES))
        if before != after:
            raise RuntimeError(f"原业务表行数发生变化：{before} -> {after}")
        for table in MEMORY_TABLES:
            expected = before_memory.get(table.name, 0)
            if after_memory[table.name] != expected:
                raise RuntimeError(f"Memory 表 {table.name} 行数意外变化。")
        print(f"before: {before}")
        print(f"after: {after}")
        print(f"memory: {after_memory}")
        print("migration applied")
        return backup_path
    finally:
        engine.dispose()


if __name__ == "__main__":
    migrate(get_database_path())
