from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Iterator
from decimal import Decimal

from fastapi import Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.container import Container
from app.models import Product


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_db(container: Container = Depends(get_container)) -> Iterator[Session]:
    db = container.db.session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_product(product_id: int, db: Session = Depends(get_db)) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return product


class RateLimiter:
    """Small in-memory sliding-window limiter for endpoints that hit external marketplaces."""

    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def __call__(self, request: Request) -> None:
        key = request.client.host if request.client else "anon"
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = int(self.window - (now - q[0])) + 1
                raise HTTPException(status_code=429, detail="Too many requests; please slow down.",
                                    headers={"Retry-After": str(retry)})
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


external_fetch_limit = RateLimiter(limit=20, window_seconds=60)


def exact_json(data) -> JSONResponse:
    """JSON response that keeps money exact: Decimal -> "123.45" (FastAPI's default turns it into a float)."""
    return JSONResponse(content=jsonable_encoder(data, custom_encoder={Decimal: lambda d: str(d)}))
