from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.db import Base


def test_alembic_upgrade_matches_models(tmp_path):
    import os

    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'm.db').as_posix()}"
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "head")
    tables = set(inspect(create_engine(url)).get_table_names())
    assert set(Base.metadata.tables) <= tables
    command.downgrade(cfg, "base")
