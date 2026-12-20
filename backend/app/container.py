"""Application wiring (settings, DB, providers, services). Tests build their own container."""
from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.db import Database
from app.providers.amazon import AmazonIndiaProvider
from app.providers.http import SafeHttpClient
from app.providers.myntra import MyntraProvider
from app.providers.registry import ProviderRegistry
from app.services.alerts import AlertEngine
from app.services.registration import SnapshotCache
from app.services.scheduler import MonitoringScheduler


@dataclass
class Container:
    settings: Settings
    db: Database
    registry: ProviderRegistry
    cache: SnapshotCache
    alerts: AlertEngine
    scheduler: MonitoringScheduler
    http: SafeHttpClient | None = None

    def close(self) -> None:
        if self.scheduler.started:
            self.scheduler.shutdown()
        if self.http is not None:
            self.http.close()


def build_registry(settings: Settings, http: SafeHttpClient) -> ProviderRegistry:
    key = settings.keepa_api_key.get_secret_value() if settings.keepa_api_key else None
    providers = [
        AmazonIndiaProvider(
            http,
            data_source=settings.amazon_data_source,
            keepa_api_key=key,
            keepa_offers=settings.keepa_offers,
            keepa_update_hours=settings.keepa_update_hours,
            page_min_spacing=settings.amazon_page_min_spacing_seconds,
        ),
        MyntraProvider(http, min_spacing=settings.myntra_min_spacing_seconds),
    ]
    return ProviderRegistry(providers, http, resolve_short_urls=settings.resolve_short_urls)


def build_container(settings: Settings, *, registry: ProviderRegistry | None = None, database: Database | None = None) -> Container:
    http = None
    if registry is None:
        http = SafeHttpClient(
            user_agent=settings.http_user_agent,
            timeout=settings.http_timeout_seconds,
            max_retries=settings.http_max_retries,
        )
        registry = build_registry(settings, http)
    db = database or Database(settings.database_url)
    alerts = AlertEngine(settings)
    scheduler = MonitoringScheduler(db.session_factory, registry, settings, alert_engine=alerts)
    return Container(settings=settings, db=db, registry=registry, cache=SnapshotCache(), alerts=alerts,
                     scheduler=scheduler, http=http)
