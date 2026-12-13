from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.settings import get_settings

_factory: sessionmaker[Session] | None = None
_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    return _engine


def configure(**options) -> None:
    """Replace the session factory (tests bind it to one connection)."""
    global _factory
    options.setdefault("bind", get_engine())
    options.setdefault("expire_on_commit", False)
    _factory = sessionmaker(**options)


def reset() -> None:
    global _factory
    _factory = None


@contextmanager
def session_scope() -> Iterator[Session]:
    if _factory is None:
        configure()
    with _factory() as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
