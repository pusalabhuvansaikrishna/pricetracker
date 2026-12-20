import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import AppSetting
from app.services.app_settings import SettingsStore


class FakeNotifier:
    def __init__(self, settings):
        self.settings = settings
        self.sent = []

    def send(self, subject, body, to, html=None):
        self.sent.append((subject, list(to), self.settings.smtp_username))
        self.html = html


@pytest.fixture
def client(container, settings):
    container.alerts.notifier = FakeNotifier(settings)
    app = create_app(settings, container)
    with TestClient(app) as c:
        c.container = container
        yield c


def field(body, name):
    return next(f for f in body["fields"] if f["name"] == name)


def test_defaults_are_described_without_secrets(client):
    body = client.get("/api/settings").json()
    assert field(body, "smtp_host") == {**field(body, "smtp_host"), "value": "smtp.gmail.com", "source": "default"}
    pw = field(body, "smtp_password")
    assert pw["value"] is None and pw["is_set"] is False
    assert body["status"]["email_ready"] is False


def test_save_secret_is_encrypted_and_never_returned(client):
    r = client.put("/api/settings", json={"values": {
        "smtp_username": "me@gmail.com", "smtp_password": "abcd efgh ijkl mnop", "email_from": "me@gmail.com",
        "email_to": "a@example.com; b@example.com",
    }})
    assert r.status_code == 200, r.text
    assert "abcd" not in r.text and "mnop" not in r.text
    body = r.json()
    assert field(body, "smtp_password")["is_set"] is True and field(body, "smtp_password")["source"] == "app"
    assert field(body, "email_to")["value"] == "a@example.com, b@example.com"
    assert body["status"]["email_ready"] is True

    c = client.container
    with c.db.session_factory() as db:
        row = db.get(AppSetting, "smtp_password")
        assert row.is_secret and "abcd" not in row.value and "abcdefgh" not in row.value
    # applied at runtime, Gmail App Password spaces removed
    assert c.settings.smtp_password.get_secret_value() == "abcdefghijklmnop"
    assert c.alerts.settings is c.settings and c.alerts.notifier.settings is c.settings
    assert c.settings.default_recipients == ["a@example.com", "b@example.com"]
    assert "abcdefgh" not in client.get("/api/settings").text


def test_reset_falls_back_to_environment(client):
    client.put("/api/settings", json={"values": {"smtp_host": "smtp.example.com"}})
    assert client.container.settings.smtp_host == "smtp.example.com"
    body = client.put("/api/settings", json={"values": {"smtp_host": None}}).json()
    assert field(body, "smtp_host")["source"] == "default" and client.container.settings.smtp_host == "smtp.gmail.com"


@pytest.mark.parametrize("values", [
    {"smtp_port": 70000},
    {"smtp_port": "abc"},
    {"smtp_use_starttls": "yes"},
    {"email_from": "not-an-email"},
    {"email_to": "ok@example.com, bad"},
    {"amazon_data_source": "scrape"},
    {"public_app_url": "javascript:alert(1)"},
    {"smtp_username": "me@gmail.com\r\nBcc: x@example.com"},
    {"smtp_password": ""},
    {"database_url": "sqlite://"},  # infrastructure settings are not editable here
])
def test_invalid_values_rejected_and_nothing_saved(client, values):
    r = client.put("/api/settings", json={"values": values})
    assert r.status_code == 422, r.text
    with client.container.db.session_factory() as db:
        assert db.scalars(select(AppSetting)).all() == []


def test_saved_settings_load_on_startup(container, settings):
    SettingsStore(settings, container.db.session_factory).save({"email_from": "me@example.com", "keepa_api_key": "K123"})
    app = create_app(settings, container)
    with TestClient(app):
        assert container.settings.email_from == "me@example.com"
        assert container.settings.keepa_api_key.get_secret_value() == "K123"


def test_lost_key_reports_unreadable_and_uses_env(container, settings, tmp_path):
    SettingsStore(settings, container.db.session_factory).save({"smtp_password": "secret-1"})
    other = Settings(**{**settings.model_dump(), "data_dir": str(tmp_path / "elsewhere"),
                        "smtp_password": "from-env"}, _env_file=None)
    store = SettingsStore(other, container.db.session_factory)
    eff = store.effective()
    assert eff.smtp_password.get_secret_value() == "from-env"
    pw = next(f for f in store.describe(eff) if f["name"] == "smtp_password")
    assert pw["unreadable"] is True and pw["source"] == "env"


def test_env_value_is_reported_as_env(container, settings):
    base = Settings(**{**settings.model_dump(), "email_from": "env@example.com"}, _env_file=None)
    store = SettingsStore(base, container.db.session_factory)
    f = next(x for x in store.describe(store.effective()) if x["name"] == "email_from")
    assert f["source"] == "env" and f["value"] == "env@example.com"


def test_test_email_endpoint(client):
    assert client.post("/api/settings/test-email", json={}).status_code == 409
    client.put("/api/settings", json={"values": {
        "smtp_username": "me@gmail.com", "smtp_password": "pw", "email_from": "me@gmail.com"}})
    r = client.post("/api/settings/test-email", json={})
    assert r.status_code == 409 and "recipient" in r.json()["detail"]
    r = client.post("/api/settings/test-email", json={"to": "x@example.com"})
    assert r.status_code == 200 and r.json()["recipients"] == ["x@example.com"]
    assert client.container.alerts.notifier.sent[-1][1:] == (["x@example.com"], "me@gmail.com")
    assert client.post("/api/settings/test-email", json={"to": "nope"}).status_code == 422


def test_test_keepa_requires_key(client):
    r = client.post("/api/settings/test-keepa", json={})
    assert r.status_code == 409


def test_test_email_and_preview_use_template(client, amazon):
    from tests.conftest import amazon_offer, amazon_snapshot

    amazon.default = lambda ident: amazon_snapshot(offers=[amazon_offer("A", 1000, name="Alpha")])
    client.post("/api/products", json={"url": "https://www.amazon.in/dp/B0TESTASIN"})
    r = client.get("/api/settings/email-preview")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "Email alerts are working" in r.text and "₹1,000.00" in r.text and "View on Amazon India" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    client.put("/api/settings", json={"values": {
        "smtp_username": "me@gmail.com", "smtp_password": "pw", "email_from": "me@gmail.com"}})
    assert client.post("/api/settings/test-email", json={"to": "x@example.com"}).status_code == 200
    assert "Email alerts are working" in client.container.alerts.notifier.html
