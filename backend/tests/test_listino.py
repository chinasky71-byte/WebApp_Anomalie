"""Prezzo della rivendita «listino»: ammesso all'operatore, da sostituire col prezzo prima
di validare e inviare."""
from __future__ import annotations

import io

import pytest

from app import reports
from app.db import Database
from app.validation import LISTINO_BLOCCO

from .conftest import causale_id, riga
from .test_invii import SMTP_OK, fake_smtp  # noqa: F401  (fixture SMTP finto)

RIV = {"r_cod": "32735", "r_den": "COMMERCIO CARNI", "r_um": "cf", "r_qta": "4"}


@pytest.fixture
def op(login, users):
    return login("op1")


@pytest.fixture
def adm(login, users):
    return login("admin")


def _riv(app, prezzo, **over):
    return riga(app, causale_id=causale_id(app, "Richiesta rivendita ad altro cliente"), **RIV, r_prezzo=prezzo, **over)


@pytest.mark.parametrize("val", ["listino", "Listino", "LISTINO", "  listino  "])
def test_operatore_puo_scrivere_listino(op, app, val):
    r = op.post("/api/anomalie", json=_riv(app, val))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["r_prezzo"] == "listino" and a["r_prezzo_listino"] is True and a["status"] == "da_validare"
    with app.state.db.read() as conn:
        row = conn.execute("SELECT r_prezzo_cent, r_prezzo_listino FROM anomalie WHERE id = ?", (a["id"],)).fetchone()
    assert tuple(row) == (None, 1)


@pytest.mark.parametrize("val", ["listino 3", "a listino", "listin", "prezzo", "list1no", "=listino"])
def test_altri_testi_rifiutati(op, app, val):
    r = op.post("/api/anomalie", json=_riv(app, val))
    assert r.status_code == 422
    assert "r_prezzo" in r.json()["detail"]["errors"]


def test_listino_non_sostituisce_i_campi_obbligatori(op, app):
    # rivendita con solo cliente, quantità e sconto: il prezzo (o «listino») resta obbligatorio
    body = riga(app, causale_id=causale_id(app, "Richiesta rivendita ad altro cliente"), **RIV, r_sconto="10")
    r = op.post("/api/anomalie", json=body)
    assert r.status_code == 422 and "r_prezzo" in r.json()["detail"]["errors"]


def test_validazione_bloccata_finche_resta_listino(op, adm, app):
    a = op.post("/api/anomalie", json=_riv(app, "listino")).json()
    b = op.post("/api/anomalie", json=_riv(app, "3,50", o_doc="999")).json()
    # in blocco: tutto o niente, con il motivo per la riga «listino»
    r = adm.post("/api/admin/anomalie/validate", json={"items": [
        {"id": a["id"], "row_version": a["row_version"]}, {"id": b["id"], "row_version": b["row_version"]}]})
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["rows"] == {str(a["id"]): LISTINO_BLOCCO} and d["listino"] == [a["id"]]
    assert adm.get(f"/api/anomalie/{b['id']}").json()["status"] == "da_validare"
    # l'elenco degli invii segnala le righe in attesa del prezzo
    assert adm.get("/api/admin/invii").json()["listino_da_prezzare"] == 1

    # il validatore scrive il prezzo: ora si valida
    r = adm.put(f"/api/anomalie/{a['id']}", json={**_riv(app, "4,37"), "row_version": a["row_version"]})
    assert r.status_code == 200 and r.json()["r_prezzo"] == "4.37" and r.json()["r_prezzo_listino"] is False
    v = r.json()
    r = adm.post("/api/admin/anomalie/validate", json={"items": [{"id": v["id"], "row_version": v["row_version"]}]})
    assert r.status_code == 200 and r.json()["items"][0]["status"] == "validata"
    assert adm.get("/api/admin/invii").json()["listino_da_prezzare"] == 0


def test_riga_validata_non_torna_a_listino(op, adm, app):
    a = op.post("/api/anomalie", json=_riv(app, "4,37")).json()
    v = adm.post("/api/admin/anomalie/validate",
                 json={"items": [{"id": a["id"], "row_version": a["row_version"]}]}).json()["items"][0]
    r = adm.put(f"/api/anomalie/{a['id']}", json={**_riv(app, "listino"), "row_version": v["row_version"]})
    assert r.status_code == 422 and "r_prezzo" in r.json()["detail"]["errors"]
    assert adm.get(f"/api/anomalie/{a['id']}").json()["r_prezzo"] == "4.37"


def test_admin_puo_salvare_listino_su_riga_da_validare(adm, app):
    # salvare non chiude la pratica: la riga resta «Da validare» e non si valida
    a = adm.post("/api/anomalie", json=_riv(app, "listino")).json()
    assert a["status"] == "da_validare" and a["r_prezzo_listino"] is True
    r = adm.post("/api/admin/anomalie/validate", json={"items": [{"id": a["id"], "row_version": a["row_version"]}]})
    assert r.status_code == 409


def test_operatore_torna_al_numero(op, app):
    a = op.post("/api/anomalie", json=_riv(app, "listino")).json()
    r = op.put(f"/api/anomalie/{a['id']}", json={**_riv(app, "2,10"), "row_version": a["row_version"]})
    assert r.status_code == 200 and r.json()["r_prezzo"] == "2.10" and r.json()["r_prezzo_listino"] is False


def test_database_rifiuta_listino_validato(op, app, users):
    a = op.post("/api/anomalie", json=_riv(app, "listino")).json()
    with pytest.raises(Exception, match="listino"):
        with app.state.db.tx() as conn:
            conn.execute("UPDATE anomalie SET status = 'validata', validated_by = ? WHERE id = ?",
                         (users["admin"], a["id"]))
    with pytest.raises(Exception, match="listino"):
        with app.state.db.tx() as conn:
            conn.execute("UPDATE anomalie SET r_prezzo_cent = 100 WHERE id = ?", (a["id"],))


def test_invio_rifiuta_listino(adm, op, app):
    # difesa in profondità: anche se una riga «listino» risultasse validata, l'invio la rifiuta
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    a = op.post("/api/anomalie", json=_riv(app, "4,37")).json()
    v = adm.post("/api/admin/anomalie/validate",
                 json={"items": [{"id": a["id"], "row_version": a["row_version"]}]}).json()["items"][0]
    with app.state.db.tx() as conn:
        conn.execute("DROP TRIGGER anomalie_listino_upd")
        conn.execute("UPDATE anomalie SET r_prezzo_cent = NULL, r_prezzo_listino = 1 WHERE id = ?", (a["id"],))
    r = adm.post("/api/admin/invii", json={"items": [{"id": v["id"], "row_version": v["row_version"]}]})
    assert r.status_code == 409 and "listino" in str(r.json()["detail"]["rows"])


def test_export_excel_e_pdf(adm, op, app):
    openpyxl = pytest.importorskip("openpyxl")
    op.post("/api/anomalie", json=_riv(app, "listino"))
    r = adm.get("/api/admin/export.xlsx?stato=tutte")
    ws = openpyxl.load_workbook(io.BytesIO(r.content))["Registro Protocollo"]
    heads = [c.value for c in ws[1]]
    cell = ws[2][heads.index("Prezzo")]
    assert cell.value == "listino" and cell.data_type == "s"
    # PDF (anteprima / righe non ancora validate): testo «listino», niente importo vuoto
    row = {"r_prezzo_listino": 1, "r_prezzo_cent": None}
    assert reports.fmt_prezzo(row) == "listino"
    assert reports.fmt_prezzo({"r_prezzo_listino": 0, "r_prezzo_cent": 437}) == "€ 4,37"


def test_migrazione_righe_esistenti(tmp_path, monkeypatch):
    """Un registro creato prima della 0004, con righe già validate e inviate: dopo la
    migrazione le righe restano com'erano, con r_prezzo_listino = 0."""
    from app import db as dbmod

    tutte = dbmod._migration_files()
    monkeypatch.setattr(dbmod, "_migration_files", lambda: [m for m in tutte if m[0] < 4])
    d = Database(str(tmp_path / "m.db"), "k" * 64)
    d.migrate()
    with d.tx() as conn:
        conn.execute("INSERT INTO users (id, username, password_hash, role, display_name, created_at, updated_at)"
                     " VALUES (1, 'admin', 'x', 'admin', 'A', 'x', 'x')")
        conn.execute("INSERT INTO invii (id, anno, prog, data_invio, settimana, mese, sent_by, recipients, esito, created_at)"
                     " VALUES (1, 2026, 1, '2026-12-14', 51, 12, 1, 'x', 'ok', 'x')")
        for i, (st, inv, pz) in enumerate((("inviata", 1, 437), ("validata", None, 120), ("da_validare", None, None)), 1):
            conn.execute(
                "INSERT INTO anomalie (id, created_by, created_at, updated_by, updated_at, status, validated_by,"
                " invio_id, o_codice_cliente, o_denominazione, o_documento, o_data, causale_id, prodotto, o_um,"
                " o_qta_milli, r_codice_cliente, r_denominazione, r_um, r_qta_milli, r_prezzo_cent)"
                " VALUES (?, 1, 'x', 1, 'x', ?, 1, ?, '1', 'A', '1', '2026-12-01', 1, 'P', 'cf', 1000, ?, ?, ?, ?, ?)",
                (i, st, inv, "2" if pz else None, "B" if pz else None, "cf" if pz else None,
                 1000 if pz else None, pz))
    monkeypatch.setattr(dbmod, "_migration_files", lambda: tutte)
    assert d.migrate() == ["0004_prezzo_listino.sql"]
    with d.read() as conn:
        rows = [tuple(r) for r in conn.execute(
            "SELECT status, r_prezzo_cent, r_prezzo_listino FROM anomalie ORDER BY id")]
        trig = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert rows == [("inviata", 437, 0), ("validata", 120, 0), ("da_validare", None, 0)]
    assert {"anomalie_listino_ins", "anomalie_listino_upd"} <= trig
    d.close()
