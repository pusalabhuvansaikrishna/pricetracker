from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.products import alert_out
from app.models import NotificationHistory, PriceAlert
from app.schemas import AlertOut, AlertUpdateIn, NotificationOut

router = APIRouter(prefix="/api", tags=["alerts"])


def _alert(alert_id: int, db: Session) -> PriceAlert:
    alert = db.get(PriceAlert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return alert


@router.patch("/alerts/{alert_id}", response_model=AlertOut)
def update_alert(alert_id: int, body: AlertUpdateIn, db: Session = Depends(get_db)):
    alert = _alert(alert_id, db)
    if body.target_price is not None:
        if alert.alert_type != "target_price":
            raise HTTPException(status_code=422, detail="target_price only applies to target_price alerts")
        alert.target_price = body.target_price
        alert.state = {k: v for k, v in (alert.state or {}).items() if k != "armed"}  # re-arm
    if body.drop_percent is not None:
        if alert.alert_type != "percent_drop":
            raise HTTPException(status_code=422, detail="drop_percent only applies to percent_drop alerts")
        alert.drop_percent = body.drop_percent
    if body.is_enabled is not None:
        alert.is_enabled = body.is_enabled
    if body.frequency is not None:
        if alert.alert_type == "cheapest_seller_change" and body.frequency != "once":
            raise HTTPException(status_code=422, detail="cheapest_seller_change alerts are one-off events (frequency 'once')")
        alert.frequency = body.frequency
    db.flush()
    return alert_out(alert)


@router.delete("/alerts/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alert(alert_id: int, db: Session = Depends(get_db)):
    db.delete(_alert(alert_id, db))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/notifications", response_model=list[NotificationOut])
def list_notifications(
    db: Session = Depends(get_db),
    product_id: int | None = None,
    status_filter: Literal["pending", "sent", "failed", "not_configured"] | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
):
    stmt = select(NotificationHistory)
    if product_id is not None:
        stmt = stmt.where(NotificationHistory.product_id == product_id)
    if status_filter:
        stmt = stmt.where(NotificationHistory.status == status_filter)
    return list(db.scalars(stmt.order_by(NotificationHistory.created_at.desc()).limit(limit)))
