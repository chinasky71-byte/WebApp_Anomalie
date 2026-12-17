"""L'app dietro i proxy delle due modalità di accesso da Internet (deploy/ACCESSO-REMOTO.md).

Caddy (127.0.0.1) inoltra Host originale, X-Forwarded-For e X-Forwarded-Proto. Uvicorn li accetta
solo da 127.0.0.1 (app.cli.TRUSTED_PROXIES): qui lo stesso middleware avvolge l'app.
"""
from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.cli import TRUSTED_PROXIES
from app.main import create_app

from .conftest import PASSWORD

PUBBLICO = "registro.esempio.ddns.net"


def _client(app, peer="127.0.0.1", host=PUBBLICO):
    wrapped = ProxyHeadersMiddleware(app, trusted_hosts=TRUSTED_PROXIES)
    return TestClient(wrapped, base_url=f"https://{host}", client=(peer, 40000))


def _ultimo_ip_audit(app, action):
    with app.state.db.read() as conn:
        row = conn.execute(
            "SELECT ip FROM audit_log WHERE action = ? ORDER BY id DESC LIMIT 1", (action,)
        ).fetchone()
    return row["ip"] if row else None


def test_ddns_ip_reale_e_cookie_sicuro(app, users):
    # Caddy (sito pubblico Let's Encrypt): Host originale, XFF = IP del client, proto https
    with _client(app) as c:
        r = c.post(
            "/api/auth/login",
            json={"username": "op1", "password": PASSWORD},
            headers={
                "Origin": f"https://{PUBBLICO}",
                "X-Forwarded-For": "203.0.113.7",
                "X-Forwarded-Proto": "https",
            },
        )
        assert r.status_code == 200
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("__Host-registro_session=")
        assert "secure" in cookie.lower() and "samesite=strict" in cookie.lower()
        csrf = r.json()["csrf_token"]
        # Richiesta autenticata con CSRF attraverso il proxy
        r = c.post("/api/auth/logout", headers={
            "Origin": f"https://{PUBBLICO}", "X-CSRF-Token": csrf,
            "X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https",
        })
        assert r.status_code == 200
        assert _ultimo_ip_audit(app, "login") == "203.0.113.7"
        assert _ultimo_ip_audit(app, "logout") == "203.0.113.7"


def test_xff_ignorato_se_non_arriva_da_caddy(app, users):
    # Un client che raggiungesse direttamente Uvicorn (ascolta solo su 127.0.0.1) non può falsare il proprio IP
    with _client(app, peer="198.51.100.9") as c:
        r = c.post("/api/auth/login", json={"username": "op1", "password": "sbagliata-123456"},
                   headers={"X-Forwarded-For": "10.0.0.1"})
        assert r.status_code == 401
        assert _ultimo_ip_audit(app, "login_fallito") == "198.51.100.9"


def test_cloudflare_host_pubblico(app, users):
    # cloudflared -> Caddy (http://127.0.0.1:8080) -> Uvicorn: Host pubblico, XFF da Cf-Connecting-Ip
    with _client(app, host="registro.miodominio.it") as c:
        r = c.post(
            "/api/auth/login",
            json={"username": "op1", "password": PASSWORD},
            headers={
                "Origin": "https://registro.miodominio.it",
                "X-Forwarded-For": "2001:db8::42",
                "X-Forwarded-Proto": "https",
            },
        )
        assert r.status_code == 200
        assert _ultimo_ip_audit(app, "login") == "2001:db8::42"


def test_origine_pubblica_configurata_anche_con_host_diverso(settings, users):
    # Se il tunnel inoltrasse un Host diverso, REGISTRO_ALLOWED_ORIGINS (impostata da
    # accesso-remoto.sh) mantiene valido il controllo dell'origine.
    from dataclasses import replace

    from .conftest import add_user

    hdr = {"Origin": "https://registro.miodominio.it", "X-Forwarded-For": "203.0.113.8"}
    body = {"username": "op9", "password": PASSWORD}

    app = create_app(settings)
    with _client(app, host="127.0.0.1:8080") as c:
        add_user(app, "op9")
        assert c.post("/api/auth/login", json=body, headers=hdr).status_code == 403

    app2 = create_app(replace(settings, allowed_origins=("https://registro.miodominio.it",)))
    with _client(app2, host="127.0.0.1:8080") as c:
        assert c.post("/api/auth/login", json=body, headers=hdr).status_code == 200
        # un'altra origine resta rifiutata
        hdr2 = dict(hdr, Origin="https://altro.example")
        assert c.post("/api/auth/login", json=body, headers=hdr2).status_code == 403


@pytest.fixture
def sec_records():
    records: list[logging.LogRecord] = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(record)

    h = H()
    logging.getLogger("registro.sicurezza").addHandler(h)
    yield records
    logging.getLogger("registro.sicurezza").removeHandler(h)


def test_riga_per_fail2ban(app, users, sec_records):
    with _client(app) as c:
        for _ in range(6):
            c.post("/api/auth/login", json={"username": "op1", "password": "sbagliata-123456"},
                   headers={"X-Forwarded-For": "203.0.113.50"})
    msgs = [r.getMessage() for r in sec_records]
    assert msgs.count("login fallito ip=203.0.113.50") == 5
    assert "login bloccato ip=203.0.113.50" in msgs


def test_filtro_fail2ban_riconosce_la_riga_del_journal():
    # Con backend systemd fail2ban confronta «<host> <programma>[<pid>]: <messaggio>»
    import re
    from pathlib import Path

    conf = Path(__file__).resolve().parents[2] / "deploy" / "fail2ban" / "registro-login.conf"
    rx = next(line.split("=", 1)[1].strip() for line in conf.read_text().splitlines()
              if line.startswith("failregex"))
    rx = re.compile(rx.replace("<ADDR>", r"(?P<ip>[0-9a-fA-F.:]+)"))
    m = rx.search("registro python[812]: WARNING registro.sicurezza: login fallito ip=203.0.113.7")
    assert m and m.group("ip") == "203.0.113.7"
    assert rx.search("registro python3: WARNING registro.sicurezza: login bloccato ip=2001:db8::5")
    # righe che non devono valere come tentativo di un altro IP
    assert not rx.search("registro python[1]: WARNING registro.sicurezza: login fallito ip=1.2.3.4 x")
    assert not rx.search('registro python[1]: INFO: 1.2.3.4:0 - "POST /api/auth/login HTTP/1.1" 401')
