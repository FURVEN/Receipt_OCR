from collections.abc import Generator

from sqlmodel import Session

from app.config import get_settings
from app.db_engine import create_database_engine, enable_sqlite_foreign_keys


settings = get_settings()
engine = create_database_engine(settings)


def get_session() -> Generator[Session, None, None]:
    with Session(engine, expire_on_commit=False) as session:
        yield session
