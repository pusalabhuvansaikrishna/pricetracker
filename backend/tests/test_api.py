import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers.base import AccessBlockedError
from tests.conftest import amazon_offer, amazon_snapshot, myntra_snapshot

AMZ = "https://www.amazon.in/Acme/dp/B0TESTASIN/ref=x"
MYN = "https://www.myntra.com/tshirts/hrx/hrx-tee/1700944/buy"


@pytest.fixture
def client(container, settings):
    app = create_app(settings, container)
    with TestClient(app) as c:
        yield c


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["database"] is True
    assert "password" not in r.text.lower()


def test_marketplaces_capabilities(client):
    data = client.get("/api/marketplaces").json()
    assert {m["code"] for m in data} == {"amazon_in", "myntra"}


def test_preview_register_dedup_and_detail(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[
        amazon_offer("A", 1000, 40, name="Alpha", featured=True), amazon_offer("B", 1100, 0, name="Bravo")])
    r = client.post("/api/products/preview", json={"url": AMZ})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert pv["marketplace"]["code"] == "amazon_in" and pv["external_id"] == "B0TESTASIN"
    assert pv["lowest_eligible_price"] == "1040.00"  # money as exact strings
    assert pv["existing_product_id"] is None

    r = client.post("/api/products", json={"url": AMZ, "interval_seconds": 120})
    assert r.status_code == 201 and r.json()["created"] is True
    pid = r.json()["product"]["id"]
    assert amazon.calls == 1  # preview snapshot reused

    r = client.post("/api/products", json={"url": "https://amazon.in/dp/B0TESTASIN"})
    assert r.status_code == 200 and r.json()["created"] is False and r.json()["product"]["id"] == pid

    detail = client.get(f"/api/products/{pid}").json()
    assert detail["summary"]["current_price"] == "1040.00"
    assert detail["summary"]["cheapest_seller"] == "Alpha"
    assert detail["monitoring"]["status"] == "active" and detail["monitoring"]["interval_seconds"] == 120

    assert len(client.get("/api/products").json()) == 1
    offers = client.get(f"/api/products/{pid}/offers").json()
    assert [o["seller_name"] for o in offers["offers"]] == ["Alpha", "Bravo"]
    stats = client.get(f"/api/products/{pid}/statistics").json()
    assert stats["current"]["spread"] == "60.00"
    hist = client.get(f"/api/products/{pid}/history", params={"range": "24h", "kind": "offers"}).json()
    assert len(hist["series"]) == 2
    oid = offers["offers"][0]["id"]
    assert client.get(f"/api/products/{pid}/offers/{oid}/history").status_code == 200
    assert client.get(f"/api/products/{pid}/offers/99999/history").status_code == 404
    assert client.get(f"/api/products/{pid}/observations").json()[0]["effective_price"] == "1040.00"


def test_unsupported_and_invalid_urls(client):
    r = client.post("/api/products/preview", json={"url": "https://www.flipkart.com/x/p/itm1"})
    assert r.status_code == 422 and r.json()["error_type"] == "unsupported_marketplace"
    r = client.post("/api/products", json={"url": "https://www.amazon.in/gp/bestsellers"})
    assert r.status_code == 422 and r.json()["error_type"] == "invalid_url"


def test_provider_failure_maps_to_502_and_nothing_registered(client, amazon):
    amazon.push(AccessBlockedError("Amazon returned a CAPTCHA"))
    r = client.post("/api/products", json={"url": AMZ})
    assert r.status_code == 502 and "CAPTCHA" in r.json()["detail"]
    assert client.get("/api/products").json() == []


def test_interval_validation(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    assert client.post("/api/products", json={"url": AMZ, "interval_seconds": 30}).status_code == 422
    pid = client.post("/api/products", json={"url": AMZ}).json()["product"]["id"]
    assert client.patch(f"/api/products/{pid}/monitor/config", json={"interval_seconds": 59}).status_code == 422
    r = client.patch(f"/api/products/{pid}/monitor/config", json={"interval_seconds": 60})
    assert r.status_code == 200 and r.json()["interval_seconds"] == 60


def test_monitor_controls(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    pid = client.post("/api/products", json={"url": AMZ}).json()["product"]["id"]
    assert client.post(f"/api/products/{pid}/monitor/pause").json()["status"] == "paused"
    assert client.post(f"/api/products/{pid}/monitor/pause").status_code == 409
    assert client.post(f"/api/products/{pid}/monitor/resume").json()["status"] == "active"
    assert client.post(f"/api/products/{pid}/monitor/stop").json()["status"] == "stopped"
    assert client.post(f"/api/products/{pid}/monitor/start").json()["status"] == "active"
    r = client.post(f"/api/products/{pid}/check")
    assert r.status_code == 200 and r.json()["status"] == "success"
    ex = client.get(f"/api/products/{pid}/executions").json()
    assert [e["trigger"] for e in ex] == ["manual", "registration"]


def test_tracking_target_seller(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha"),
                                                           amazon_offer("B", 1100, name="Bravo")])
    pid = client.post("/api/products", json={"url": AMZ}).json()["product"]["id"]
    offers = client.get(f"/api/products/{pid}/offers").json()["offers"]
    bravo = next(o for o in offers if o["seller_name"] == "Bravo")
    r = client.patch(f"/api/products/{pid}/monitor/config",
                     json={"tracking_target": "seller", "target_seller_id": bravo["seller_id"]})
    assert r.status_code == 200
    s = client.get(f"/api/products/{pid}").json()["summary"]
    assert s["tracked_price"] == "1100.00" and s["tracked_label"] == "Seller: Bravo"
    assert client.patch(f"/api/products/{pid}/monitor/config", json={"tracking_target": "seller"}).status_code == 422


def test_alerts_and_notifications_api(client, amazon):
    amazon.push(amazon_snapshot(offers=[amazon_offer("A", 1200)]), amazon_snapshot(offers=[amazon_offer("A", 900)]))
    pid = client.post("/api/products", json={"url": AMZ}).json()["product"]["id"]
    assert client.post(f"/api/products/{pid}/alerts", json={"alert_type": "target_price"}).status_code == 422
    r = client.post(f"/api/products/{pid}/alerts", json={"alert_type": "target_price", "target_price": "1000"})
    assert r.status_code == 201
    aid = r.json()["id"]
    assert client.post(f"/api/products/{pid}/check").json()["status"] == "success"
    notes = client.get("/api/notifications").json()
    assert len(notes) == 1 and notes[0]["new_price"] == "900.00" and notes[0]["status"] == "not_configured"
    assert client.get(f"/api/products/{pid}").json()["target_reached"] is True
    dash = client.get("/api/dashboard").json()
    assert dash["totals"]["targets_reached"] == 1 and dash["totals"]["price_drops"] == 1
    assert client.patch(f"/api/alerts/{aid}", json={"is_enabled": False}).json()["is_enabled"] is False
    assert client.delete(f"/api/alerts/{aid}").status_code == 204
    assert client.get(f"/api/products/{pid}/alerts").json() == []


def test_myntra_variants_api(client, myntra):
    myntra.default = lambda ident: myntra_snapshot()
    pid = client.post("/api/products", json={"url": MYN}).json()["product"]["id"]
    variants = client.get(f"/api/products/{pid}/variants").json()["variants"]
    assert [v["label"] for v in variants] == ["S", "M"]
    m = variants[1]
    assert (m["current_lowest"], m["current_highest"], m["current_average"]) == ("259.00", "299.00", "279.00")
    r = client.get(f"/api/products/{pid}/variants/{m['id']}/history", params={"range": "all"})
    assert r.status_code == 200 and r.json()["series"][0]["label"] == "Size M"
    r = client.post(f"/api/products/{pid}/alerts", json={"alert_type": "target_price", "target_price": "200",
                                                        "scope": "variant", "variant_id": m["id"]})
    assert r.status_code == 201 and r.json()["variant_label"] == "M"


def test_delete_product(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    pid = client.post("/api/products", json={"url": AMZ}).json()["product"]["id"]
    assert client.delete(f"/api/products/{pid}").status_code == 204
    assert client.get(f"/api/products/{pid}").status_code == 404


def test_list_sorting_and_filters(client, amazon, myntra):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000)])
    myntra.default = lambda ident: myntra_snapshot()
    client.post("/api/products", json={"url": AMZ})
    client.post("/api/products", json={"url": MYN})
    by_price = client.get("/api/products", params={"sort": "price", "order": "asc"}).json()
    assert [p["marketplace"]["code"] for p in by_price] == ["myntra", "amazon_in"]
    assert len(client.get("/api/products", params={"marketplace": "myntra"}).json()) == 1
    assert len(client.get("/api/products", params={"q": "acme"}).json()) == 1


def test_alert_emails_and_frequency_api(client, amazon):
    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")])
    r = client.post("/api/products", json={"url": "https://amazon.in/dp/B0TESTASIN", "alert_emails": ["bad address"]})
    assert r.status_code == 422
    r = client.post("/api/products", json={"url": AMZ, "alert_emails": [" a@example.com ", "A@example.com", "b@ex.in"]})
    assert r.status_code == 201, r.text
    product = r.json()["product"]
    pid = product["id"]
    assert product["alert_emails"] == ["a@example.com", "b@ex.in"]  # trimmed, case-insensitive dedupe

    r = client.patch(f"/api/products/{pid}", json={"alert_emails": ["x@example.com\nBcc: evil@example.com"]})
    assert r.status_code == 422  # header injection rejected
    r = client.patch(f"/api/products/{pid}", json={"alert_emails": []})
    assert r.status_code == 200 and r.json()["alert_emails"] == []
    r = client.patch(f"/api/products/{pid}", json={"alert_emails": [f"u{i}@example.com" for i in range(11)]})
    assert r.status_code == 422

    r = client.post(f"/api/products/{pid}/alerts", json={"alert_type": "target_price", "target_price": "900",
                                                         "frequency": "daily"})
    assert r.status_code == 201 and r.json()["frequency"] == "daily"
    aid = r.json()["id"]
    assert client.patch(f"/api/alerts/{aid}", json={"frequency": "hourly"}).json()["frequency"] == "hourly"
    assert client.patch(f"/api/alerts/{aid}", json={"frequency": "weekly"}).status_code == 422

    r = client.post(f"/api/products/{pid}/alerts", json={"alert_type": "cheapest_seller_change", "frequency": "hourly"})
    assert r.status_code == 201 and r.json()["frequency"] == "once"
    assert client.patch(f"/api/alerts/{r.json()['id']}", json={"frequency": "daily"}).status_code == 422

    r = client.post(f"/api/products/{pid}/test-email")
    assert r.status_code == 409 and "not configured" in r.json()["detail"]
