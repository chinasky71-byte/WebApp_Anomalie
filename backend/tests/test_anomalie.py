"""Validazioni server-side e ciclo di vita di una riga (stati del mockup)."""
from __future__ import annotations

import pytest

from app.validation import RIV2REQ, RIVREQ

from .conftest import causale_id, riga


@pytest.fixture
def op(login, users):
    return login("op1")


@pytest.fixture
def adm(login, users):
    return login("admin")


def errors_of(r):
    assert r.status_code == 422, r.text
    return r.json()["detail"]["errors"]


# ------------------------------------------------------------ salvataggio riga completa


def test_riga_completa_salvata_da_validare(op, app):
    r = op.post("/api/anomalie", json=riga(app))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["status"] == "da_validare"
    assert a["o_qta"] == "11.222" and a["o_um"] == "kg"
    assert a["row_version"] == 1
    assert a["created_by"]["display_name"] == "Op1"
    assert a["invio_effettuato"] is False and a["invio_prog"] is None
    assert a["agente"] is None  # colonna G vuota in questa versione
    assert a["causale_label"] == "Reso/Distruzione (merce non idonea)"


def test_riga_vuota_o_parziale_rifiutata(op, app):
    errs = errors_of(op.post("/api/anomalie", json={}))
    for f in ("o_cod", "o_den", "o_doc", "o_data", "causale_id", "o_prod", "o_um", "o_qta"):
        assert errs[f] == "Campo obbligatorio"
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_den="   ")))
    assert list(errs) == ["o_den"]
    # nulla è stato salvato
    assert op.get("/api/anomalie").json()["total"] == 0


@pytest.mark.parametrize("qta", ["4", "120"])
def test_cf_accetta_interi(op, app, qta):
    r = op.post("/api/anomalie", json=riga(app, o_um="cf", o_qta=qta))
    assert r.status_code == 201
    assert r.json()["o_qta"] == qta


@pytest.mark.parametrize("qta", ["2,5", "2.0", "0", "-3", "03", "1e3", "abc"])
def test_cf_rifiuta_decimali_e_non_positivi(op, app, qta):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_um="cf", o_qta=qta)))
    assert errs["o_qta"] == "Con cf solo numeri interi positivi (es. 4)"


@pytest.mark.parametrize("qta,atteso", [("11,222", "11.222"), ("13.61", "13.61"), ("8", "8"), ("0,001", "0.001")])
def test_kg_fino_a_tre_decimali(op, app, qta, atteso):
    r = op.post("/api/anomalie", json=riga(app, o_um="kg", o_qta=qta))
    assert r.status_code == 201, r.text
    assert r.json()["o_qta"] == atteso


@pytest.mark.parametrize("qta", ["11,2222", "1.0001", "0", "0,000", ",5", "-1"])
def test_kg_rifiuta_quarta_cifra_decimale_e_zero(op, app, qta):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_um="kg", o_qta=qta)))
    assert "al massimo 3 decimali" in errs["o_qta"]


def test_um_non_ammessa(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_um="lt")))
    assert errs["o_um"] == "U.M. ammesse: cf o kg"


def test_numeri_json_accettati(op, app):
    r = op.post("/api/anomalie", json=riga(app, o_um="cf", o_qta=4, o_cod=38370))
    assert r.status_code == 201


def test_codice_e_documento_solo_cifre(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_cod="12A", o_doc="DOC1")))
    assert errs["o_cod"] == errs["o_doc"] == "Questo campo accetta solo cifre"


def test_lunghezze_massime_e_caratteri_di_controllo(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_den="A" * 81, o_prod="riga1\nriga2")))
    assert errs["o_den"] == "Al massimo 80 caratteri"
    assert errs["o_prod"] == "Contiene caratteri non ammessi"


def test_data_non_valida(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_data="2026-02-30")))
    assert "Data non valida" in errs["o_data"]
    errs = errors_of(op.post("/api/anomalie", json=riga(app, o_data="10/12/2026")))
    assert "Data non valida" in errs["o_data"]


def test_campi_sconosciuti_rifiutati(op, app):
    r = op.post("/api/anomalie", json=riga(app, status="validata"))
    assert r.status_code == 422
    r = op.post("/api/anomalie", json=riga(app, invio_prog=5))
    assert r.status_code == 422


# ------------------------------------------------------------ causali con valore


def test_prezzo_senza_valore_rifiutato(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Prezzo €"))))
    assert errs["causale_value"] == "Prezzo €: inserisci l'importo"


def test_sconto_senza_valore_rifiutato(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Sconto %"))))
    assert errs["causale_value"] == "Sconto %: inserisci la percentuale"


@pytest.mark.parametrize("val,err", [("0", "maggiore di 0"), ("3,555", "2 decimali"), ("abc", "2 decimali")])
def test_prezzo_valori_non_validi(op, app, val, err):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Prezzo €"), causale_value=val)))
    assert err in errs["causale_value"]


@pytest.mark.parametrize("val", ["0", "100,5", "150"])
def test_sconto_fuori_intervallo(op, app, val):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Sconto %"), causale_value=val)))
    assert errs["causale_value"] in ("Lo sconto deve essere tra 0 e 100",)


def test_prezzo_e_sconto_validi(op, app):
    r = op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Prezzo €"), causale_value="3,6"))
    assert r.status_code == 201
    assert r.json()["causale_value"] == "3.60" and r.json()["causale_value_kind"] == "eur"
    r = op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Sconto %"), causale_value="50"))
    assert r.status_code == 201
    assert r.json()["causale_value"] == "50"


def test_valore_con_causale_che_non_lo_prevede(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_value="5")))
    assert errs["causale_value"] == "Questa causale non prevede un valore"


def test_causale_inesistente_o_disattivata(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=9999)))
    assert errs["causale_id"] == "Causale non valida"
    cid = causale_id(app, "Manca da sede")
    with app.state.db.tx() as conn:
        conn.execute("UPDATE causali SET active = 0 WHERE id = ?", (cid,))
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=cid)))
    assert errs["causale_id"] == "Causale non valida"


# ------------------------------------------------------------ rivendita


RIV_OK = {"r_cod": "32735", "r_den": "COMMERCIO CARNI", "r_um": "kg", "r_qta": "13,61", "r_prezzo": "4,37"}


def test_rivendita_obbligatoria_con_causale_rivendita(op, app):
    cid = causale_id(app, "Richiesta rivendita ad altro cliente")
    errs = errors_of(op.post("/api/anomalie", json=riga(app, causale_id=cid)))
    assert {k: v for k, v in errs.items()} == {f: RIV2REQ for f in ("r_cod", "r_den", "r_um", "r_qta", "r_prezzo")}
    r = op.post("/api/anomalie", json=riga(app, causale_id=cid, **RIV_OK))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["r_prezzo"] == "4.37" and a["r_qta"] == "13.61" and a["r_doc"] == "" and a["r_sconto"] == ""


def test_rivendita_compilata_con_altra_causale(op, app):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, r_den="SOLE")))
    assert set(errs) == {"r_cod", "r_um", "r_qta", "r_prezzo"}
    assert all(v == RIVREQ for v in errs.values())
    errs = errors_of(op.post("/api/anomalie", json=riga(app, r_sconto="50")))
    assert set(errs) == {"r_cod", "r_den", "r_um", "r_qta", "r_prezzo"}


def test_rivendita_facoltativi_e_regole_numeriche(op, app):
    r = op.post("/api/anomalie", json=riga(app, **RIV_OK, r_doc="ric.ddt", r_data="2026-12-12", r_sconto="12,5"))
    assert r.status_code == 201, r.text
    assert r.json()["r_sconto"] == "12.5" and r.json()["r_doc"] == "ric.ddt"
    errs = errors_of(op.post("/api/anomalie", json=riga(app, **{**RIV_OK, "r_um": "cf", "r_qta": "2,5"})))
    assert errs["r_qta"] == "Con cf solo numeri interi positivi (es. 4)"
    errs = errors_of(op.post("/api/anomalie", json=riga(app, **{**RIV_OK, "r_prezzo": "0"})))
    assert errs["r_prezzo"] == "Il prezzo deve essere maggiore di 0"
    errs = errors_of(op.post("/api/anomalie", json=riga(app, **RIV_OK, r_sconto="101")))
    assert errs["r_sconto"] == "Lo sconto deve essere tra 0 e 100"


def test_note_e_ddt(op, app):
    r = op.post("/api/anomalie", json=riga(app, note="Cliente avvisato", ddt_n="376527", ddt_firm="si"))
    assert r.status_code == 201
    assert r.json()["ddt_firm"] == "si"
    errs = errors_of(op.post("/api/anomalie", json=riga(app, ddt_firm="forse")))
    assert "ddt_firm" in errs


def test_testo_con_formula_salvato_come_testo(op, app):
    """La neutralizzazione delle formule avviene nell'export (Fase 3); qui il testo resta com'è."""
    r = op.post("/api/anomalie", json=riga(app, o_den="=HYPERLINK(\"x\")", note="<script>alert(1)</script>"))
    assert r.status_code == 201
    assert r.json()["o_den"] == "=HYPERLINK(\"x\")"


# ------------------------------------------------------------ permessi e stati


def test_operatore_vede_solo_le_proprie(login, users, app):
    op1, op2 = login("op1"), login("op2")
    a = op1.post("/api/anomalie", json=riga(app)).json()
    op2.post("/api/anomalie", json=riga(app, o_cod="1"))
    assert op1.get("/api/anomalie").json()["total"] == 1
    assert op2.get(f"/api/anomalie/{a['id']}").status_code == 404
    r = op2.put(f"/api/anomalie/{a['id']}", json={**riga(app), "row_version": 1})
    assert r.status_code == 404
    assert op2.delete(f"/api/anomalie/{a['id']}").status_code == 404


def test_admin_vede_tutte_con_filtri(login, users, app):
    op1, op2, adm = login("op1"), login("op2"), login("admin")
    op1.post("/api/anomalie", json=riga(app))
    op2.post("/api/anomalie", json=riga(app))
    lst = adm.get("/api/anomalie").json()
    assert lst["total"] == 2 and lst["counts"]["da_validare"] == 2
    assert adm.get(f"/api/anomalie?created_by={users['op2']}").json()["total"] == 1
    assert adm.get("/api/anomalie?status=validata").json()["total"] == 0
    assert adm.get("/api/anomalie?status=boh").status_code == 422
    # l'operatore non può usare il filtro per vedere le righe altrui
    assert op1.get(f"/api/anomalie?created_by={users['op2']}").json()["total"] == 1
    assert op1.get(f"/api/anomalie?created_by={users['op2']}").json()["items"][0]["created_by"]["id"] == users["op1"]


def test_modifica_con_row_version(op, app):
    a = op.post("/api/anomalie", json=riga(app)).json()
    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app, o_qta="12"), "row_version": 1})
    assert r.status_code == 200 and r.json()["row_version"] == 2 and r.json()["o_qta"] == "12"
    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app, o_qta="13"), "row_version": 1})
    assert r.status_code == 409
    assert r.json()["detail"]["current"]["o_qta"] == "12"
    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app, o_qta="1,23456"), "row_version": 2})
    assert r.status_code == 422


def test_ciclo_correzione_e_validazione(login, users, app):
    op, adm = login("op1"), login("admin")
    a = op.post("/api/anomalie", json=riga(app, causale_id=causale_id(app, "Sconto %"), causale_value="35")).json()

    r = adm.post(f"/api/admin/anomalie/{a['id']}/request-correction",
                 json={"note": "In fattura lo sconto è 30%, non 35%.", "row_version": 1})
    assert r.status_code == 200
    assert r.json()["status"] == "da_correggere" and r.json()["correction_note"].startswith("In fattura")

    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app, causale_id=causale_id(app, "Sconto %"), causale_value="30"), "row_version": 2})
    assert r.status_code == 200
    assert r.json()["status"] == "da_validare" and r.json()["correction_note"] is None

    r = adm.post("/api/admin/anomalie/validate", json={"items": [{"id": a["id"], "row_version": 2}]})
    assert r.status_code == 409  # versione non più attuale
    r = adm.post("/api/admin/anomalie/validate", json={"items": [{"id": a["id"], "row_version": 3}]})
    assert r.status_code == 200
    v = r.json()["items"][0]
    assert v["status"] == "validata" and v["validated_at"]

    # Validata: sola lettura per l'operatore
    r = op.put(f"/api/anomalie/{a['id']}", json={**riga(app), "row_version": v["row_version"]})
    assert r.status_code == 409
    assert op.delete(f"/api/anomalie/{a['id']}").status_code == 409
    # L'amministratore può ancora correggerla prima dell'invio
    r = adm.put(f"/api/anomalie/{a['id']}", json={**riga(app), "row_version": v["row_version"]})
    assert r.status_code == 200 and r.json()["status"] == "validata"


def test_validazione_tutto_o_niente(login, users, app):
    op, adm = login("op1"), login("admin")
    a = op.post("/api/anomalie", json=riga(app)).json()
    b = op.post("/api/anomalie", json=riga(app)).json()
    adm.post("/api/admin/anomalie/validate", json={"items": [{"id": b["id"], "row_version": 1}]})
    r = adm.post("/api/admin/anomalie/validate",
                 json={"items": [{"id": a["id"], "row_version": 1}, {"id": b["id"], "row_version": 2}]})
    assert r.status_code == 409
    assert adm.get(f"/api/anomalie/{a['id']}").json()["status"] == "da_validare"


def test_riga_inviata_bloccata_per_tutti(login, users, app):
    op, adm = login("op1"), login("admin")
    a = op.post("/api/anomalie", json=riga(app)).json()
    with app.state.db.tx() as conn:  # simula l'invio della Fase 3
        conn.execute(
            "INSERT INTO invii (id, anno, prog, data_invio, settimana, mese, sent_by, recipients, esito, created_at)"
            " VALUES (1, 2026, 241, '2026-12-14', 51, 12, ?, 'x', 'ok', 'x')", (users["admin"],))
        conn.execute("UPDATE anomalie SET status = 'inviata', invio_id = 1, validated_by = ? WHERE id = ?",
                     (users["admin"], a["id"]))
    g = op.get(f"/api/anomalie/{a['id']}").json()
    assert g["invio_effettuato"] is True
    assert (g["data_invio"], g["invio_prog"], g["settimana"], g["mese"]) == ("2026-12-14", 241, 51, 12)
    assert adm.put(f"/api/anomalie/{a['id']}", json={**riga(app), "row_version": 1}).status_code == 409
    assert adm.delete(f"/api/anomalie/{a['id']}").status_code == 409
    r = adm.post(f"/api/admin/anomalie/{a['id']}/request-correction", json={"note": "x", "row_version": 1})
    assert r.status_code == 409
    assert adm.get("/api/anomalie?invio_prog=241").json()["total"] == 1


def test_cancellazione_logica(op, app):
    a = op.post("/api/anomalie", json=riga(app)).json()
    assert op.delete(f"/api/anomalie/{a['id']}").status_code == 200
    assert op.get(f"/api/anomalie/{a['id']}").status_code == 404
    with app.state.db.read() as conn:
        row = conn.execute("SELECT deleted_at FROM anomalie WHERE id = ?", (a["id"],)).fetchone()
    assert row["deleted_at"] is not None


def test_audit_traccia_operazioni(login, users, app):
    op, adm = login("op1"), login("admin")
    a = op.post("/api/anomalie", json=riga(app)).json()
    op.put(f"/api/anomalie/{a['id']}", json={**riga(app, o_qta="5"), "row_version": 1})
    log = adm.get(f"/api/admin/audit?entity=anomalie&entity_id={a['id']}").json()["items"]
    actions = [e["action"] for e in log]
    assert actions == ["anomalia_modificata", "anomalia_creata"]
    assert '"o_qta": "5"' in log[0]["after"] and '"o_qta": "11.222"' in log[0]["before"]


@pytest.mark.parametrize("campo,valore", [("o_cod", "٣٨٣٧٠"), ("o_doc", "３７４５３１"), ("o_qta", "١١")])
def test_cifre_non_ascii_rifiutate(op, app, campo, valore):
    errs = errors_of(op.post("/api/anomalie", json=riga(app, **{campo: valore})))
    assert campo in errs
