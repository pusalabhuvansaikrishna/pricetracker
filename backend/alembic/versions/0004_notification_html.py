"""store the HTML version of each notification email

Revision ID: 0004_notification_html
Revises: 0003_app_settings
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa


revision = "0004_notification_html"
down_revision = "0003_app_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("notification_history") as batch:
        batch.add_column(sa.Column("body_html", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("notification_history") as batch:
        batch.drop_column("body_html")
