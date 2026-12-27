"""备份 SQLite 后幂等创建 Conversation v1 表，并核对原有数据。"""

import hashlib
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studyos.core.config import get_database_path
from studyos.database.models import (
    Conversation, ConversationMessage, ConversationMessageAttachment, ConversationInsight,
)
from studyos.database.session import create_sqlite_engine


NEW_TABLES = (
    Conversation.__table__, ConversationMessage.__table__,
    ConversationMessageAttachment.__table__, ConversationInsight.__table__,
)
REQUIRED_OLD_TABLES = {
    "courses", "knowledge_points", "problems", "mistakes", "study_sessions",
    "problem_attachments", "learner_profiles", "course_memories",
    "knowledge_point_memories", "learning_episodes",
}


def table_counts(path: Path, tables: set[str]) -> dict[str, int]:
    """表名只来自数据库元数据，不接受客户端输入。"""
    with sqlite3.connect(path) as connection:
        return {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in sorted(tables)
        }


def file_hash(path: Path) -> str:
    """对备份文件计算 SHA256，便于核查备份。"""
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def migrate(database_path: Path, backup_dir: Path | None = None) -> Path | None:
    """仅创建缺失的新表；首次修改前完整备份，重复执行不写入。"""
    database_path = database_path.expanduser().resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{database_path}")
    engine = create_sqlite_engine(database_path)
    try:
        existing = set(inspect(engine).get_table_names())
        missing_old = REQUIRED_OLD_TABLES - existing
        if missing_old:
            raise RuntimeError(f"数据库缺少旧表：{sorted(missing_old)}")
        new_names = {table.name for table in NEW_TABLES}
        missing = [table for table in NEW_TABLES if table.name not in existing]
        old_tables = existing - new_names - {"sqlite_sequence"}
        before_old = table_counts(database_path, old_tables)
        before_new = table_counts(database_path, existing & new_names)
        if not missing:
            print("already applied: conversations")
            print(f"old table counts: {before_old}")
            print(f"conversation table counts: {before_new}")
            return None

        target_dir = (backup_dir or database_path.parent / "backups").expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        backup_path = target_dir / (
            "studyos-before-conversations-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".db"
        )
        with sqlite3.connect(database_path) as source, sqlite3.connect(backup_path) as backup:
            source.backup(backup)
        print(f"backup: {backup_path}")
        print(f"backup size: {backup_path.stat().st_size}")
        print(f"backup sha256: {file_hash(backup_path)}")

        for table in missing:
            table.create(bind=engine, checkfirst=True)
        after_old = table_counts(database_path, old_tables)
        after_new = table_counts(database_path, new_names)
        if before_old != after_old:
            raise RuntimeError(f"旧表行数发生变化：{before_old} -> {after_old}")
        for name in new_names:
            if after_new[name] != before_new.get(name, 0):
                raise RuntimeError(f"新表行数意外变化：{name}")
        print(f"old table counts before: {before_old}")
        print(f"old table counts after: {after_old}")
        print(f"conversation table counts: {after_new}")
        return backup_path
    finally:
        engine.dispose()


if __name__ == "__main__":
    migrate(get_database_path())
