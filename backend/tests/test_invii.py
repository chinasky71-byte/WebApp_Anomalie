"""Fase 3: impostazioni SMTP, invii con PDF, export Excel."""
from __future__ import annotations

import io
import smtplib
from datetime import date

import pytest

from app import reports

from .conftest import causale_id, riga

SMTP_OK = {
    "host": "smtp.example.org", "port": 587, "security": "starttls", "username": "registro",
    "password": "segreta", "from_addr": "registro@example.org", "to": ["fileni@example.org"],
    "cc": ["copia@example.org"],
}


class FakeSMTP:
    sent: list = []
    fail: Exception | None = None
    refuse: dict = {}
    during_send = None  # funzione chiamata mentre l'email "parte" (per simulare richieste concorrenti)

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        pass

    def starttls(self, context=None):
        pass

    def login(self, u, p):
        if FakeSMTP.fail:
            raise FakeSMTP.fail

    def send_message(self, msg):
        if FakeSMTP.during_send:
            FakeSMTP.during_send()
        FakeSMTP.sent.append(msg)
        return dict(FakeSMTP.refuse)

    def quit(self):
        pass

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent = []
    FakeSMTP.fail = None
    FakeSMTP.refuse = {}
    FakeSMTP.during_send = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


@pytest.fixture
def adm(login, users):
    return login("admin")


@pytest.fixture
def op(login, users):
    return login("op1")


def validated_rows(op, adm, app, n=2, **over):
    ids = []
    for k in range(n):
        r = op.post("/api/anomalie", json=riga(app, o_doc=str(1000 + k), **over))
        assert r.status_code == 201, r.text
        ids.append(r.json())
    r = adm.post("/api/admin/anomalie/validate",
                 json={"items": [{"id": a["id"], "row_version": a["row_version"]} for a in ids]})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def test_smtp_solo_admin(op):
    assert op.get("/api/admin/settings/smtp").status_code == 403
    assert op.put("/api/admin/settings/smtp", json=SMTP_OK).status_code == 403


def test_smtp_password_mai_restituita(adm):
    r = adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    assert r.status_code == 200, r.text
    assert "password" not in r.json() and r.json()["password_set"] is True
    # password omessa = invariata
    body = dict(SMTP_OK)
    body.pop("password")
    assert adm.put("/api/admin/settings/smtp", json=body).json()["password_set"] is True
    assert adm.put("/api/admin/settings/smtp", json=dict(body, password="")).json()["password_set"] is False


@pytest.mark.parametrize("campo,valore", [
    ("to", ["non-una-email"]), ("from_addr", "x@"), ("host", "smtp.example.org\r\nRCPT"),
    ("subject", "Invio {prog} {segreto}"), ("subject", "Invio {prog.real.x}"), ("subject", "{prog:>999999999}"),
    ("from_name", "Reg\r\nBcc: x@y.it"),
])
def test_smtp_valori_non_validi(adm, campo, valore):
    r = adm.put("/api/admin/settings/smtp", json=dict(SMTP_OK, **{campo: valore}))
    assert r.status_code == 422, r.text


def test_smtp_prova(adm, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    r = adm.post("/api/admin/settings/smtp/test", json={"to": "prova@example.org"})
    assert r.status_code == 200, r.text
    assert fake_smtp.sent[-1]["To"] == "prova@example.org"
    fake_smtp.fail = smtplib.SMTPAuthenticationError(535, b"no")
    r = adm.post("/api/admin/settings/smtp/test", json={})
    assert r.status_code == 502 and "password" in r.json()["detail"]


def test_invio_completo(adm, op, app, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    rows = validated_rows(op, adm, app, n=3)
    lst = adm.get("/api/admin/invii").json()
    assert len(lst["pending"]) == 3 and lst["next_prog"] == 1 and lst["smtp_ready"]
    r = adm.post("/api/admin/invii", json={"items": lst["pending"]})
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["prog"] == 1 and inv["righe"] == 3 and inv["esito"] == "inviato"
    today = date.today()
    assert inv["data_invio"] == today.isoformat()
    assert inv["settimana"] == today.isocalendar()[1] and inv["mese"] == today.month
    msg = fake_smtp.sent[-1]
    assert msg["To"] == "fileni@example.org" and msg["Cc"] == "copia@example.org"
    att = [p for p in msg.iter_attachments()]
    assert att and att[0].get_content_type() == "application/pdf"
    assert att[0].get_content().startswith(b"%PDF")
    # righe aggiornate: protocollo valorizzato, sola lettura
    a = op.get(f"/api/anomalie/{rows[0]['id']}").json()
    assert a["status"] == "inviata" and a["invio_effettuato"] and a["invio_prog"] == 1
    assert a["settimana"] == inv["settimana"] and a["o_allegato_n"] == 1
    assert op.put(f"/api/anomalie/{a['id']}", json=dict(riga(app), row_version=a["row_version"])).status_code == 409
    # il prossimo invio è il 2
    assert adm.get("/api/admin/invii").json()["next_prog"] == 2


def test_invio_fallito_non_segna_nulla(adm, op, app, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    validated_rows(op, adm, app, n=1)
    pending = adm.get("/api/admin/invii").json()["pending"]
    fake_smtp.fail = smtplib.SMTPServerDisconnected("giù")
    r = adm.post("/api/admin/invii", json={"items": pending})
    assert r.status_code == 502
    lst = adm.get("/api/admin/invii").json()
    assert lst["items"] == [] and len(lst["pending"]) == 1


def test_invio_rifiuta_righe_cambiate_e_prog_duplicato(adm, op, app):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    rows = validated_rows(op, adm, app, n=2)
    r = adm.post("/api/admin/invii", json={"items": [{"id": rows[0]["id"], "row_version": 1}]})
    assert r.status_code == 409
    r = adm.post("/api/admin/invii", json={"items": [{"id": rows[0]["id"], "row_version": rows[0]["row_version"]}], "prog": 7})
    assert r.status_code == 201 and r.json()["prog"] == 7
    r = adm.post("/api/admin/invii", json={"items": [{"id": rows[1]["id"], "row_version": rows[1]["row_version"]}], "prog": 7})
    assert r.status_code == 409


def test_invio_senza_smtp(adm, op, app):
    validated_rows(op, adm, app, n=1)
    r = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]})
    assert r.status_code == 409 and "SMTP" in r.json()["detail"]


def test_reinvio_e_pdf(adm, op, app, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    validated_rows(op, adm, app, n=2)
    inv = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]}).json()
    r = adm.get(f"/api/admin/invii/{inv['id']}/pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert r.headers["content-type"] == "application/pdf"
    n = len(fake_smtp.sent)
    assert adm.post(f"/api/admin/invii/{inv['id']}/reinvia").status_code == 200
    assert len(fake_smtp.sent) == n + 1 and "nuovo invio" in fake_smtp.sent[-1]["Subject"]
    assert op.get(f"/api/admin/invii/{inv['id']}/pdf").status_code == 403


def test_anteprima_pdf(adm, op, app):
    validated_rows(op, adm, app, n=1, note="Nota con € e «virgolette»")
    r = adm.get("/api/admin/invii/anteprima.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_export_excel(adm, op, app):
    openpyxl = pytest.importorskip("openpyxl")
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    sconto = causale_id(app, "Sconto %")
    r = op.post("/api/anomalie", json=riga(app, causale_id=sconto, causale_value="50", o_den="=HYPERLINK(\"x\")",
                                            r_cod="32735", r_den="COMMERCIO", r_um="cf", r_qta="4", r_prezzo="4,37"))
    a = r.json()
    adm.post("/api/admin/anomalie/validate", json={"items": [{"id": a["id"], "row_version": a["row_version"]}]})
    adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]})
    r = adm.get("/api/admin/export.xlsx")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    ws = wb["Registro Protocollo"]
    heads = [c.value for c in ws[1]]
    assert "Archivio PDF" not in heads and "Reso" not in heads and "PTF" not in heads
    assert heads[0] == "Invio Effettuato" and len(heads) == len(reports.XLSX_COLS)
    row = [c for c in ws[2]]
    assert row[0].value == "ü" and row[0].font.name == "Wingdings"
    assert row[1].fill.fgColor.rgb.endswith("CCFFFF")
    assert row[7].value == "=HYPERLINK(\"x\")" and row[7].data_type == "s"  # testo, non formula
    assert row[10].value == "Sconto 50%"
    assert row[12].value == 11.222
    assert row[20].value == pytest.approx(4.37)
    assert ws["A1"].fill.fgColor.rgb.endswith("99FFCC") and ws["O1"].fill.fgColor.rgb.endswith("000000")
    assert op.get("/api/admin/export.xlsx").status_code == 403


def test_numerazione_allegati():
    rows = [
        {"id": 1, "o_codice_cliente": "1", "o_documento": "10", "r_codice_cliente": None, "r_denominazione": None},
        {"id": 2, "o_codice_cliente": "1", "o_documento": "10", "r_codice_cliente": "9", "r_denominazione": "X", "r_documento": "77"},
        {"id": 3, "o_codice_cliente": "2", "o_documento": "11", "r_codice_cliente": "9", "r_denominazione": "X", "r_documento": "77"},
        {"id": 4, "o_codice_cliente": "3", "o_documento": "12", "r_codice_cliente": None, "r_denominazione": None},
    ]
    assert reports.numera_allegati(rows) == {1: (1, None), 2: (1, 2), 3: (3, 2), 4: (4, None)}


def test_password_smtp_mai_in_chiaro(adm):
    r = adm.put("/api/admin/settings/smtp", json=dict(SMTP_OK, security="none"))
    assert r.status_code == 422 and "security" in r.json()["detail"]["errors"]
    r = adm.put("/api/admin/settings/smtp", json=dict(SMTP_OK, security="none", host="localhost"))
    assert r.status_code == 200


def test_righe_bloccate_durante_l_email(adm, op, app, fake_smtp):
    """Mentre l'email parte nessuno può modificare, rimandare in correzione o cancellare le righe."""
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    rows = validated_rows(op, adm, app, n=1)
    a = rows[0]
    seen = {}

    def concorrente():
        cur = adm.get(f"/api/anomalie/{a['id']}").json()
        seen["status"] = cur["status"]
        seen["put"] = adm.put(f"/api/anomalie/{a['id']}", json=dict(riga(app, o_prod="CAMBIATO"),
                                                                    row_version=cur["row_version"])).status_code
        seen["corr"] = adm.post(f"/api/admin/anomalie/{a['id']}/request-correction",
                                json={"note": "x", "row_version": cur["row_version"]}).status_code

    fake_smtp.during_send = concorrente
    r = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]})
    assert r.status_code == 201 and r.json()["righe"] == 1
    assert seen == {"status": "inviata", "put": 409, "corr": 409}
    assert op.get(f"/api/anomalie/{a['id']}").json()["o_prod"] == "PRD 107481"


def test_invio_fallito_ripristina_le_righe(adm, op, app, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    rows = validated_rows(op, adm, app, n=2)
    fake_smtp.fail = smtplib.SMTPServerDisconnected("giù")
    pending = adm.get("/api/admin/invii").json()["pending"]
    assert adm.post("/api/admin/invii", json={"items": pending}).status_code == 502
    for a in rows:
        cur = op.get(f"/api/anomalie/{a['id']}").json()
        assert cur["status"] == "validata" and cur["invio_prog"] is None and cur["o_allegato_n"] is None
    # si può riprovare con le versioni aggiornate, e il numero 1 è ancora libero
    fake_smtp.fail = None
    r = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]})
    assert r.status_code == 201 and r.json()["prog"] == 1


def test_consegna_parziale_registrata(adm, op, app, fake_smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    validated_rows(op, adm, app, n=1)
    fake_smtp.refuse = {"copia@example.org": (550, b"no")}
    r = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]})
    assert r.status_code == 201
    assert r.json()["esito"] == "inviato_parziale" and r.json()["rifiutati"] == ["copia@example.org"]


def test_pdf_salvato_resta_identico(adm, op, app):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    validated_rows(op, adm, app, n=1)
    inv = adm.post("/api/admin/invii", json={"items": adm.get("/api/admin/invii").json()["pending"]}).json()
    pdf1 = adm.get(f"/api/admin/invii/{inv['id']}/pdf").content
    cid = causale_id(app, "Reso/Distruzione (merce non idonea)")
    assert adm.put(f"/api/admin/causali/{cid}", json={"label": "Distruzione merce non idonea"}).status_code == 200
    assert adm.get(f"/api/admin/invii/{inv['id']}/pdf").content == pdf1
