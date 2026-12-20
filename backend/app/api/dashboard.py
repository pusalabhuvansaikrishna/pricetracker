from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import exact_json, get_container, get_db
from app.api.serializers import product_out
from app.container import Container
from app.models import Marketplace, MonitoringConfiguration, MonitoringExecutionLog, NotificationHistory, Product
from app.schemas import CapabilitiesOut, MarketplaceInfoOut

router = APIRouter(prefix="/api", tags=["dashboard"])

EXAMPLES = {
    "amazon_in": "https://www.amazon.in/dp/B0XXXXXXXX",
    "myntra": "https://www.myntra.com/tshirts/brand/name/12345678/buy",
    "flipkart": "https://www.flipkart.com/some-product/p/itmXXXXXXXXXXXX?pid=XXXXXXXXXXXXXXXX",
    "decathlon_in": "https://www.decathlon.in/p/8xxxxxx/some-product",
    "web": "https://shop.example.in/products/some-product",
}


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), c: Container = Depends(get_container)):
    products = [product_out(db, p) for p in db.scalars(select(Product).join(Marketplace)).unique()]
    now = datetime.now(UTC)
    week_ago = now - timedelta(days=7)
    counts = dict(db.execute(select(MonitoringConfiguration.status, func.count()).group_by(MonitoringConfiguration.status)).all())
    distribution: dict[str, dict] = {}
    for p in products:
        d = distribution.setdefault(p.marketplace.code, {"code": p.marketplace.code, "name": p.marketplace.name, "count": 0})
        d["count"] += 1

    drops = [p for p in products if p.summary.direction == "down"]
    drops.sort(key=lambda p: p.summary.percent_change or 0)
    recent_updates = sorted(
        [p for p in products if p.summary.last_checked_at], key=lambda p: p.summary.last_checked_at, reverse=True
    )[:8]
    failures_24h = db.scalar(
        select(func.count()).select_from(MonitoringExecutionLog)
        .where(MonitoringExecutionLog.status == "failed", MonitoringExecutionLog.started_at >= now - timedelta(hours=24))
    )
    checks_24h = db.scalar(
        select(func.count()).select_from(MonitoringExecutionLog)
        .where(MonitoringExecutionLog.started_at >= now - timedelta(hours=24))
    )
    notes_7d = db.scalar(select(func.count()).select_from(NotificationHistory).where(NotificationHistory.created_at >= week_ago))
    return exact_json({
        "totals": {
            "products": len(products),
            "active_monitors": counts.get("active", 0),
            "paused_monitors": counts.get("paused", 0),
            "stopped_monitors": counts.get("stopped", 0),
            "price_drops": len(drops),
            "targets_reached": sum(1 for p in products if p.target_reached),
            "checks_24h": checks_24h or 0,
            "failures_24h": failures_24h or 0,
            "notifications_7d": notes_7d or 0,
        },
        "marketplaces": sorted(distribution.values(), key=lambda d: -d["count"]),
        "price_drops": drops[:8],
        "targets_reached": [p for p in products if p.target_reached][:8],
        "recent_updates": recent_updates,
        "scheduler": {
            "running": c.scheduler.started,
            "tick_seconds": c.settings.scheduler_tick_seconds,
            "next_dispatch_at": c.scheduler.next_dispatch_time(),
        },
        "email_configured": c.settings.smtp_configured,
        "default_recipient_configured": bool(c.settings.default_recipients),
    })


@router.get("/marketplaces", response_model=list[MarketplaceInfoOut])
def marketplaces(c: Container = Depends(get_container)):
    return [
        MarketplaceInfoOut(
            code=p.code, name=p.name, base_url=p.base_url, example_url=EXAMPLES.get(p.code, p.base_url),
            capabilities=CapabilitiesOut(**p.capabilities().__dict__),
        )
        for p in c.registry.all()
    ]
