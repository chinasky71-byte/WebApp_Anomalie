"""RBAC e pannello admin: utenti e causali."""
from __future__ import annotations

import pytest

from .conftest import PASSWORD, causale_id, riga


def _admin_routes(app):
    """Tutte le rotte /api/admin dichiarate (lette dallo schema OpenAPI)."""
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/api/admin"):
            for method in ops:
                yield method.upper(), (
                    path.replace("{anomalia_id}", "1").replace("{user_id}", "1").replace("{causale_id}", "1")
                )


def test_esistono_rotte_admin(app):
    assert len(list(_admin_routes(app))) >= 10


def test_operatore_riceve_403_su_ogni_rotta_admin(app, login, users):
    op = login("op1")
    for method, path in _admin_routes(app):
        r = op.tc.request(method, path, json={}, headers={"X-CSRF-Token": op.csrf})
        assert r.status_code == 403, f"{method} {path} -> {r.status_code}"


def test_anonimo_riceve_401_su_ogni_rotta_admin(app, client):
    for method, path in _admin_routes(app):
        r = client.request(method, path, json={})
        assert r.status_code == 401, f"{method} {path} -> {r.status_code}"


# ------------------------------------------------------------ utenti


def test_crea_operatore_con_cambio_password_obbligatorio(login, users, client):
    adm = login("admin")
    r = adm.post("/api/admin/users", json={"username": "mario.rossi", "display_name": "Mario Rossi",
                                           "role": "operatore", "password": "Provvisoria-2026!"})
    assert r.status_code == 201, r.text
    assert r.json()["must_change_password"] is True
    assert "password_hash" not in r.json()
    r = adm.post("/api/admin/users", json={"username": "MARIO.ROSSI", "display_name": "x", "password": "Provvisoria-2026!"})
    assert r.status_code == 409
    r = adm.post("/api/admin/users", json={"username": "x y", "display_name": "x", "password": "Provvisoria-2026!"})
    assert r.status_code == 422
    r = adm.post("/api/admin/users", json={"username": "breve", "display_name": "x", "password": "corta"})
    assert r.status_code == 422


def test_disattivazione_chiude_le_sessioni(login, users):
    adm, op = login("admin"), login("op1")
    assert op.get("/api/anomalie").status_code == 200
    r = adm.put(f"/api/admin/users/{users['op1']}", json={"active": False})
    assert r.status_code == 200 and r.json()["active"] is False
    assert op.get("/api/anomalie").status_code == 401


def test_rinomina_e_reset_password(login, users, client):
    adm = login("admin")
    r = adm.put(f"/api/admin/users/{users['op2']}", json={"username": "operatore2", "display_name": "Operatore 2"})
    assert r.status_code == 200 and r.json()["username"] == "operatore2"
    r = adm.post(f"/api/admin/users/{users['op2']}/password", json={"password": "Nuova-Provvisoria-7"})
    assert r.status_code == 200
    r = client.post("/api/auth/login", json={"username": "operatore2", "password": "Nuova-Provvisoria-7"})
    assert r.status_code == 200 and r.json()["user"]["must_change_password"] is True


def test_resta_almeno_un_admin(login, users):
    adm = login("admin")
    assert adm.put(f"/api/admin/users/{users['admin']}", json={"active": False}).status_code == 409
    assert adm.put(f"/api/admin/users/{users['admin']}", json={"role": "operatore"}).status_code == 409


# ------------------------------------------------------------ causali


def test_causali_tendina_per_operatore(login, users):
    op = login("op1")
    items = op.get("/api/causali").json()["items"]
    assert [c["label"] for c in items][:2] == ["Non ordinato", "Richiesta rivendita ad altro cliente"]
    assert len(items) == 11


def test_gestione_causali(login, users, app):
    adm, op = login("admin"), login("op1")
    r = adm.post("/api/admin/causali", json={"label": "Reso"})
    assert r.status_code == 422  # troppo generica
    r = adm.post("/api/admin/causali", json={"label": "Prezzo errato in bolla", "value_kind": "eur"})
    assert r.status_code == 201
    new = r.json()
    assert new["sort_order"] == 120
    assert adm.post("/api/admin/causali", json={"label": "prezzo errato in bolla"}).status_code == 409
    assert any(c["id"] == new["id"] for c in op.get("/api/causali").json()["items"])

    # disattivazione: sparisce dalla tendina, le righe esistenti restano valide
    a = op.post("/api/anomalie", json=riga(app, causale_id=new["id"], causale_value="2")).json()
    assert adm.put(f"/api/admin/causali/{new['id']}", json={"active": False}).status_code == 200
    assert all(c["id"] != new["id"] for c in op.get("/api/causali").json()["items"])
    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app, causale_id=new["id"], causale_value="3"), "row_version": 1})
    assert r.status_code == 200

    # tipo di valore non modificabile se la causale è in uso
    r = adm.put(f"/api/admin/causali/{new['id']}", json={"value_kind": "percent"})
    assert r.status_code == 409
    lst = adm.get("/api/admin/causali").json()["items"]
    assert next(c for c in lst if c["id"] == new["id"])["in_uso"] == 1


def test_flag_richiede_rivendita_configurabile(login, users, app):
    adm, op = login("admin"), login("op1")
    cid = causale_id(app, "Cambio destinazione")
    adm.put(f"/api/admin/causali/{cid}", json={"richiede_rivendita": True})
    r = op.post("/api/anomalie", json=riga(app, causale_id=cid))
    assert r.status_code == 422
    assert set(r.json()["detail"]["errors"]) == {"r_cod", "r_den", "r_um", "r_qta", "r_prezzo"}


@pytest.mark.parametrize("payload", [{"label": "x" * 61}, {"label": "Ok", "value_kind": "altro"}, {"label": "Ok", "extra": 1}])
def test_causale_input_non_valido(login, users, payload):
    adm = login("admin")
    assert adm.post("/api/admin/causali", json=payload).status_code == 422


def test_login_admin_password(client, users):
    assert client.post("/api/auth/login", json={"username": "admin", "password": PASSWORD}).status_code == 200
