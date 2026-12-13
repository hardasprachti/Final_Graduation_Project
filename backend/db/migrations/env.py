from alembic import context
from sqlalchemy import create_engine

from backend.db.models import Base
from backend.settings import get_settings


def run() -> None:
    engine = create_engine(get_settings().database_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
