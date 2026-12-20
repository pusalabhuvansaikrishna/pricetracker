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
    insp = inspect(create_engine(url))
    tables = set(insp.get_table_names())
    assert set(Base.metadata.tables) <= tables
    for name, table in Base.metadata.tables.items():
        db_cols = {c["name"] for c in insp.get_columns(name)}
        assert set(table.columns.keys()) <= db_cols, f"{name}: missing {set(table.columns.keys()) - db_cols}"
    command.downgrade(cfg, "base")
