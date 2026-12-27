"""数据库引擎、会话工厂和初始化逻辑。"""

from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from studyos.core.config import get_database_path
from studyos.database.base import Base


def create_sqlite_engine(database_path: Path) -> Engine:
    """创建启用外键约束的 SQLite 引擎。"""

    resolved_path = database_path.expanduser().resolve()
    resolved_path.parent.mkdir(parents=True, exist_ok=True)
    database_engine = create_engine(f"sqlite:///{resolved_path.as_posix()}",
                                    connect_args={"timeout": 10})

    @event.listens_for(database_engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection: object, _: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    return database_engine


def create_session_factory(database_engine: Engine) -> sessionmaker[Session]:
    """为指定引擎创建会话工厂。"""

    return sessionmaker(bind=database_engine, expire_on_commit=False)


def init_database(database_engine: Engine) -> None:
    """创建尚不存在的 StudyOS 数据表，不覆盖已有数据。"""

    from studyos.database import models  # noqa: F401

    Base.metadata.create_all(bind=database_engine)


DATABASE_PATH = get_database_path()
engine = create_sqlite_engine(DATABASE_PATH)
SessionLocal = create_session_factory(engine)
