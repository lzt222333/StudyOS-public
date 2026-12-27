"""StudyOS 测试公共 fixture。"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from studyos.database.session import create_session_factory, create_sqlite_engine, init_database
from studyos.ui.remote_auth import PASSWORD_SETTING, make_password_record


TEST_PASSWORD_RECORD = make_password_record("仅用于自动化测试的临时访问密码2026", salt=b"test-only-salt!!")


@pytest.fixture(autouse=True)
def configured_test_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试只使用固定的假密码记录，不读取正式访问密码。"""

    monkeypatch.setenv(PASSWORD_SETTING, TEST_PASSWORD_RECORD)


@pytest.fixture
def database_engine(tmp_path: Path) -> Iterator[Engine]:
    """为每个测试创建独立 SQLite 数据库。"""

    engine = create_sqlite_engine(tmp_path / "studyos_test.db")
    init_database(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(database_engine: Engine) -> sessionmaker[Session]:
    """返回绑定测试数据库的会话工厂。"""

    return create_session_factory(database_engine)
