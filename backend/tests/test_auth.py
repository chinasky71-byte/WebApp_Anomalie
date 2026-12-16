"""Login, cookie di sessione, CSRF, limite ai tentativi, cambio password obbligatorio."""
from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import PASSWORD, add_user


def test_login_imposta_cookie_sicuro(client, users):
    r = client.post("/api/auth/login", json={"username": "op1", "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["role"] == "operatore"
    assert body["csrf_token"]
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-registro_session=")
    for attr in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert attr.lower() in cookie.lower()
    assert "domain" not in cookie.lower()


def test_password_non_salvata_in_chiaro(app, client, users):
    with app.state.db.read() as conn:
        h = conn.execute("SELECT password_hash FROM users WHERE username = 'op1'").fetchone()[0]
    assert h.startswith("$argon2id$")
    assert PASSWORD not in h


def test_username_case_insensitive(client, users):
    r = client.post("/api/auth/login", json={"username": "OP1", "password": PASSWORD})
    assert r.status_code == 200


def test_credenziali_errate(client, users):
    r = client.post("/api/auth/login", json={"username": "op1", "password": "sbagliata-12345"})
    assert r.status_code == 401
    r2 = client.post("/api/auth/login", json={"username": "nessuno", "password": "sbagliata-12345"})
    assert r2.status_code == 401
    assert r.json()["detail"] == r2.json()["detail"]  # nessuna enumerazione degli utenti


def test_utente_disattivato_non_accede(app, client):
    add_user(app, "spento", active=False)
    r = client.post("/api/auth/login", json={"username": "spento", "password": PASSWORD})
    assert r.status_code == 401


def test_rate_limit_login(client, users):
    for _ in range(5):
        r = client.post("/api/auth/login", json={"username": "op1", "password": "sbagliata-12345"})
        assert r.status_code == 401
    r = client.post("/api/auth/login", json={"username": "op1", "password": PASSWORD})
    assert r.status_code == 429  # bloccato anche con la password giusta
    assert int(r.headers["Retry-After"]) > 0


def test_rate_limit_per_ip_su_utenti_diversi(client, users):
    for i in range(5):
        client.post("/api/auth/login", json={"username": f"utente{i}", "password": "sbagliata-12345"})
    r = client.post("/api/auth/login", json={"username": "op2", "password": PASSWORD})
    assert r.status_code == 429


def test_senza_sessione_401(client, users):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/anomalie").status_code == 401
    assert client.get("/api/causali").status_code == 401


def test_csrf_obbligatorio(login, users, app):
    op = login("op1")
    from .conftest import riga

    r = op.tc.post("/api/anomalie", json=riga(app))  # senza header
    assert r.status_code == 403
    r = op.tc.post("/api/anomalie", json=riga(app), headers={"X-CSRF-Token": "falso"})
    assert r.status_code == 403
    r = op.post("/api/anomalie", json=riga(app))
    assert r.status_code == 201


def test_origin_estranea_rifiutata(client, users):
    r = client.post(
        "/api/auth/login",
        json={"username": "op1", "password": PASSWORD},
        headers={"Origin": "https://sito-malevolo.example"},
    )
    assert r.status_code == 403
    r = client.post(
        "/api/auth/login",
        json={"username": "op1", "password": PASSWORD},
        headers={"Origin": "https://testserver"},
    )
    assert r.status_code == 200


def test_logout_chiude_la_sessione(login, users):
    op = login("op1")
    assert op.get("/api/auth/me").status_code == 200
    cookie = dict(op.tc.cookies)
    assert op.post("/api/auth/logout").status_code == 200
    # Anche riusando il vecchio cookie la sessione non esiste più
    tc = TestClient(op.tc.app, base_url="https://testserver", cookies=cookie)
    assert tc.get("/api/auth/me").status_code == 401


def test_sessione_scaduta_per_inattivita(app, login, users):
    op = login("op1")
    with app.state.db.tx() as conn:
        conn.execute("UPDATE sessions SET last_seen = '2000-01-01T00:00:00Z'")
    assert op.get("/api/auth/me").status_code == 401


def test_cambio_password_obbligatorio_al_primo_accesso(app, login, client):
    add_user(app, "nuovo", must_change=True)
    u = login("nuovo")
    assert u.get("/api/auth/me").json()["user"]["must_change_password"] is True
    assert u.get("/api/anomalie").status_code == 403
    r = u.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "corta"})
    assert r.status_code == 422
    r = u.post("/api/auth/password", json={"current_password": "sbagliata", "new_password": "Una-Nuova-Password-9"})
    assert r.status_code == 400
    r = u.post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "Una-Nuova-Password-9"})
    assert r.status_code == 200
    assert u.get("/api/anomalie").status_code == 200
    assert client.post("/api/auth/login", json={"username": "nuovo", "password": "Una-Nuova-Password-9"}).status_code == 200


def test_header_di_sicurezza(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"
