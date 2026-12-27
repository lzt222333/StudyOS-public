"""只新增题目附件表，正式库升级前使用 SQLite backup API 备份。"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import inspect

# 允许从项目根目录外直接运行该迁移脚本。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studyos.core.config import get_database_path
from studyos.database.models import ProblemAttachment
from studyos.database.session import create_sqlite_engine


BUSINESS_TABLES = (
    "courses", "knowledge_points", "problems", "mistakes", "study_sessions"
)


def table_counts(database_path: Path) -> dict[str, int]:
    """读取升级前后原有业务表的行数。"""

    with sqlite3.connect(database_path) as connection:
        return {
            table: connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in BUSINESS_TABLES
        }


def migrate(database_path: Path, backup_dir: Path | None = None) -> Path | None:
    """幂等迁移；只有首次创建新表时生成安全备份。"""

    database_path = database_path.expanduser().resolve()
    if not database_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{database_path}")
    engine = create_sqlite_engine(database_path)
    try:
        if inspect(engine).has_table(ProblemAttachment.__tablename__):
            print("already applied: problem_attachments")
            return None
        before = table_counts(database_path)
        target_dir = (backup_dir or database_path.parent / "backups").resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        backup_path = target_dir / (
            "studyos-before-problem-attachments-"
            + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".db"
        )
        with sqlite3.connect(database_path) as source, sqlite3.connect(backup_path) as backup:
            source.backup(backup)
        print(f"backup: {backup_path}")
        ProblemAttachment.__table__.create(bind=engine, checkfirst=True)
        after = table_counts(database_path)
        if before != after:
            raise RuntimeError(f"原业务表行数发生变化：{before} -> {after}")
        with sqlite3.connect(database_path) as connection:
            attachment_count = connection.execute(
                "SELECT COUNT(*) FROM problem_attachments"
            ).fetchone()[0]
        if attachment_count != 0:
            raise RuntimeError("新附件表创建后不是空表。")
        print(f"before: {before}")
        print(f"after: {after}")
        print("problem_attachments: 0")
        print("migration applied")
        return backup_path
    finally:
        engine.dispose()


if __name__ == "__main__":
    migrate(get_database_path())
