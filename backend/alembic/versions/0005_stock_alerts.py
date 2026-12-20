"""back-in-stock / out-of-stock alert types

Revision ID: 0005_stock_alerts
Revises: 0004_notification_html
Create Date: 2026-12-20
"""
from alembic import op


revision = "0005_stock_alerts"
down_revision = "0004_notification_html"
branch_labels = None
depends_on = None

OLD = "alert_type IN ('target_price','percent_drop','cheapest_seller_change','seller_unavailable','seller_available')"
NEW = ("alert_type IN ('target_price','percent_drop','cheapest_seller_change','seller_unavailable','seller_available',"
       "'back_in_stock','out_of_stock')")


def upgrade() -> None:
    with op.batch_alter_table("price_alerts") as batch:
        batch.drop_constraint("ck_alert_type", type_="check")
        batch.create_check_constraint("ck_alert_type", NEW)


def downgrade() -> None:
    op.execute("DELETE FROM price_alerts WHERE alert_type IN ('back_in_stock','out_of_stock')")
    with op.batch_alter_table("price_alerts") as batch:
        batch.drop_constraint("ck_alert_type", type_="check")
        batch.create_check_constraint("ck_alert_type", OLD)
