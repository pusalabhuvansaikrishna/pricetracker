"""per-product alert recipients and alert reminder frequency

Revision ID: 0002_alert_recipients_frequency
Revises: 0001_initial
Create Date: 2026-12-20
"""
from alembic import op
import sqlalchemy as sa


revision = "0002_alert_recipients_frequency"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("products") as batch:
        batch.add_column(sa.Column("alert_emails", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
    with op.batch_alter_table("price_alerts") as batch:
        batch.add_column(sa.Column("frequency", sa.String(length=16), nullable=False, server_default="once"))
        batch.add_column(sa.Column("last_notified_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_check_constraint("ck_alert_frequency", "frequency IN ('once','hourly','daily')")
    with op.batch_alter_table("notification_history") as batch:
        batch.add_column(sa.Column("recipients", sa.Text(), nullable=True))
        batch.add_column(sa.Column("is_reminder", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("notification_history") as batch:
        batch.drop_column("is_reminder")
        batch.drop_column("recipients")
    with op.batch_alter_table("price_alerts") as batch:
        batch.drop_constraint("ck_alert_frequency", type_="check")
        batch.drop_column("last_notified_at")
        batch.drop_column("frequency")
    with op.batch_alter_table("products") as batch:
        batch.drop_column("alert_emails")
