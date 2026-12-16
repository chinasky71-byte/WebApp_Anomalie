from __future__ import annotations

import secrets
import warnings

import pytest

warnings.filterwarnings("ignore", category=DeprecationWarning)

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import utcnow  # noqa: E402
from app.main import create_app  # noqa: E402

PASSWORD = "Password-di-prova-1"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        db_path=str(tmp_path / "registro.db"),
        db_key=secrets.token_hex(32),
        cookie_secure=True,
        login_fail_delay_seconds=0,
        # parametri Argon2id ridotti solo per velocizzare i test
        argon2_time_cost=1,
        argon2_memory_kib=8192,
        argon2_parallelism=1,
    )


@pytest.fixture
def app(settings):
    return create_app(settings)


class Client:
    """TestClient con sessione e token CSRF già impostati."""

    def __init__(self, tc: TestClient, csrf: str | None):
        self.tc = tc
        self.csrf = csrf

    def _h(self, headers=None):
        h = dict(headers or {})
        if self.csrf:
            h.setdefault("X-CSRF-Token", self.csrf)
        return h

    def get(self, url, **kw):
        return self.tc.get(url, **kw)

    def post(self, url, json=None, headers=None, **kw):
        return self.tc.post(url, json=json, headers=self._h(headers), **kw)

    def put(self, url, json=None, headers=None, **kw):
        return self.tc.put(url, json=json, headers=self._h(headers), **kw)

    def delete(self, url, headers=None, **kw):
        return self.tc.delete(url, headers=self._h(headers), **kw)


def add_user(app, username, role="operatore", must_change=False, active=True, password=PASSWORD):
    pw = app.state.passwords
    now = utcnow()
    with app.state.db.tx() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, role, display_name, active, must_change_password,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (username, pw.hash(password), role, username.title(), int(active), int(must_change), now, now),
        )
        return cur.lastrowid


@pytest.fixture
def client(app):
    with TestClient(app, base_url="https://testserver") as tc:
        yield tc


@pytest.fixture
def login(app, client):
    """login(username) -> Client autenticato (nuovo TestClient con il proprio cookie jar).

    Il lifespan (apertura del database) è avviato una sola volta dalla fixture `client`.
    """

    def _login(username, password=PASSWORD):
        tc = TestClient(app, base_url="https://testserver")
        r = tc.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return Client(tc, r.json()["csrf_token"])

    return _login


@pytest.fixture
def users(app, client):
    """Un admin e due operatori già attivi (password già cambiata)."""
    return {
        "admin": add_user(app, "admin", "admin"),
        "op1": add_user(app, "op1"),
        "op2": add_user(app, "op2"),
    }


def causale_id(app, label):
    with app.state.db.read() as conn:
        return conn.execute("SELECT id FROM causali WHERE label = ?", (label,)).fetchone()[0]


def riga(app, **over):
    """Riga completa e valida (come la salverebbe la griglia)."""
    base = {
        "o_cod": "38370",
        "o_den": "AMENDOLA",
        "o_doc": "374531",
        "o_data": "2026-12-10",
        "causale_id": causale_id(app, "Reso/Distruzione (merce non idonea)"),
        "causale_value": "",
        "o_prod": "PRD 107481",
        "o_um": "kg",
        "o_qta": "11,222",
    }
    base.update(over)
    return base
