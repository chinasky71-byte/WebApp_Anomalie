"""Scansioni nel campo «Allegato PTF»: compressione, caricamento, collegamento alle righe,
secondo allegato dell'email nello stesso ordine delle righe."""
from __future__ import annotations

import io
import smtplib
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image, ImageDraw

from app import allegati, scansioni
from app.routers import invii

from .conftest import riga
from .test_invii import SMTP_OK, FakeSMTP


# ------------------------------------------------------------------ file di prova


def documento(w=2480, h=3508, colore=False, fondo=(238, 232, 220)) -> Image.Image:
    """Foglio A4 a 300 dpi con testo e righe; con colore=True un'annotazione a penna blu e rossa."""
    im = Image.new("RGB", (w, h), fondo)
    d = ImageDraw.Draw(im)
    for y in range(300, h - 300, 60):
        d.line([(150, y), (w - 150, y)], fill=(90, 90, 90), width=2)
        d.text((180, y + 15), "COSCE DI POLLO  cf 12  4,20  784512", fill=(10, 10, 10))
    if colore:
        d.line([(400, 800), (1800, 900)], fill=(20, 40, 180), width=8)
        d.ellipse([1200, 1500, 1700, 1700], outline=(200, 20, 20), width=10)
        d.line([(400, 2400), (1800, 2500)], fill=(20, 40, 180), width=8)
    return im


def jpeg_bytes(im: Image.Image, **kw) -> bytes:
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92, **kw)
    return b.getvalue()


def pdf_bytes(pagine: int) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(unit="mm", format="A4")
    for k in range(pagine):
        pdf.add_page()
        pdf.image(io.BytesIO(jpeg_bytes(documento(1240, 1754))), 0, 0, 210, 297)
        pdf.set_font("helvetica", size=20)
        pdf.text(20, 20, f"pagina {k + 1}")
    return bytes(pdf.output())


# ------------------------------------------------------------------ compressione


def test_tipo_reale_dai_primi_byte():
    assert scansioni.tipo_reale(b"\xff\xd8\xff\xe0....") == "jpeg"
    assert scansioni.tipo_reale(b"\x89PNG\r\n\x1a\n....") == "png"
    assert scansioni.tipo_reale(b"%PDF-1.7\n") == "pdf"
    assert scansioni.tipo_reale(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert scansioni.tipo_reale(b"\x00\x00\x00\x18ftypheic....") == "heic"
    assert scansioni.tipo_reale(b"MZ\x90\x00 eseguibile") is None
    assert scansioni.tipo_reale(b"<html><script>") is None
    # il nome del file non conta: un eseguibile chiamato .jpg resta rifiutato
    with pytest.raises(scansioni.ScanError, match="Formato non ammesso"):
        scansioni.elabora(b"MZ\x90\x00" + b"\x00" * 100)


def test_scansione_bianco_e_nero_ridotta_in_grigio():
    data = jpeg_bytes(documento())
    tipo, pagine = scansioni.elabora(data)
    assert tipo == "jpeg" and len(pagine) == 1
    p = pagine[0]
    assert not p.colore
    assert (p.larghezza, p.altezza) == (1240, 1754)  # A4 a 150 dpi
    assert len(p.jpeg) <= scansioni.MAX_PAGE_BYTES < len(data)
    out = Image.open(io.BytesIO(p.jpeg))
    assert out.mode == "L"
    # carta grigia/ingiallita resa bianca
    assert out.getpixel((60, 60)) >= 250


def test_annotazioni_colorate_restano_a_colori():
    _, pagine = scansioni.elabora(jpeg_bytes(documento(colore=True)))
    assert pagine[0].colore
    assert Image.open(io.BytesIO(pagine[0].jpeg)).mode == "RGB"


def test_foto_da_telefono_orientata_e_senza_metadati():
    im = documento(colore=True).rotate(90, expand=True)  # come la salva il telefono
    exif = Image.Exif()
    exif[0x0112] = 6        # orientamento: da ruotare
    exif[0x010F] = "Telefono di prova"
    data = jpeg_bytes(im, exif=exif)
    _, pagine = scansioni.elabora(data)
    p = pagine[0]
    assert p.altezza > p.larghezza  # foglio dritto, verticale
    out = Image.open(io.BytesIO(p.jpeg))
    assert not out.getexif() and "exif" not in out.info


def test_png_trasparente_e_immagine_piccola_non_ingrandita():
    im = Image.new("RGBA", (600, 400), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([50, 50, 300, 200], fill=(0, 0, 0, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    tipo, pagine = scansioni.elabora(b.getvalue())
    assert tipo == "png" and (pagine[0].larghezza, pagine[0].altezza) == (600, 400)
    out = Image.open(io.BytesIO(pagine[0].jpeg)).convert("L")
    assert out.getpixel((500, 350)) >= 250  # trasparenza → bianco carta


def test_pdf_multipagina_rasterizzato():
    tipo, pagine = scansioni.elabora(pdf_bytes(3))
    assert tipo == "pdf" and len(pagine) == 3
    assert all(p.jpeg.startswith(b"\xff\xd8\xff") and len(p.jpeg) <= scansioni.MAX_PAGE_BYTES for p in pagine)


def test_pdf_troppe_pagine_e_pdf_rotto():
    with pytest.raises(scansioni.ScanError, match="al massimo 10"):
        scansioni.elabora(pdf_bytes(scansioni.MAX_PAGES + 1))
    with pytest.raises(scansioni.ScanError, match="PDF non leggibile"):
        scansioni.elabora(b"%PDF-1.4\n" + b"spazzatura" * 50)
    with pytest.raises(scansioni.ScanError, match="non leggibile"):
        scansioni.elabora(b"\xff\xd8\xff\xe0" + b"\x00" * 200)


def test_nome_file_ripulito():
    assert allegati.clean_name("C:\\Users\\x\\scan 1.pdf") == "scan 1.pdf"
    assert allegati.clean_name("../../etc/passwd") == "passwd"
    assert allegati.clean_name("a\x00b\x1bc.jpg") == "abc.jpg"
    assert allegati.clean_name("") == "scansione"
    assert len(allegati.clean_name("x" * 300 + ".jpeg")) <= 120


# ------------------------------------------------------------------ API


@pytest.fixture
def adm(login, users):
    return login("admin")


@pytest.fixture
def op(login, users):
    return login("op1")


@pytest.fixture
def op2(login, users):
    return login("op2")


def upload(c, data: bytes, nome="scansione.jpg"):
    return c.tc.post("/api/allegati", params={"nome": nome}, content=data,
                     headers=c._h({"Content-Type": "application/octet-stream"}))


@pytest.fixture(scope="module")
def scan_jpeg():
    return jpeg_bytes(documento(colore=True))


def test_upload_compressione_e_permessi(op, op2, adm, scan_jpeg):
    r = upload(op, scan_jpeg, "C:\\scanner\\ddt 784512.jpg")
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["nome"] == "ddt 784512.jpg" and a["tipo"] == "jpeg" and a["pagine"] == 1
    assert a["bytes_originale"] == len(scan_jpeg) and a["bytes"] < a["bytes_originale"]
    img = op.get(f"/api/allegati/{a['id']}/pagine/1.jpg")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert img.content.startswith(b"\xff\xd8\xff")
    assert "default-src 'none'" in img.headers["content-security-policy"]
    # un altro operatore non lo vede; l'amministratore sì
    assert op2.get(f"/api/allegati/{a['id']}").status_code == 404
    assert op2.get(f"/api/allegati/{a['id']}/pagine/1.jpg").status_code == 404
    assert adm.get(f"/api/allegati/{a['id']}").status_code == 200
    assert op.get(f"/api/allegati/{a['id']}/pagine/2.jpg").status_code == 404


def test_upload_rifiuti(op, client):
    r = upload(op, b"MZ\x90\x00" * 100, "virus.jpg")
    assert r.status_code == 422 and "Formato non ammesso" in r.json()["detail"]
    assert upload(op, b"").status_code == 422
    r = upload(op, b"\xff\xd8\xff" + b"\x00" * (scansioni.MAX_UPLOAD_BYTES + 1))
    assert r.status_code == 413
    # senza token CSRF o senza sessione
    r = op.tc.post("/api/allegati", content=b"\xff\xd8\xff")
    assert r.status_code == 403
    assert client.post("/api/allegati", content=b"\xff\xd8\xff").status_code == 401


def test_collegamento_alla_riga(op, op2, adm, app, scan_jpeg):
    a1 = upload(op, scan_jpeg).json()
    r = op.post("/api/anomalie", json=riga(app, allegato_id=a1["id"]))
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["allegato"]["id"] == a1["id"] and row["allegato"]["pagine"] == 1
    # una seconda riga dello stesso documento condivide la stessa scansione
    r2 = op.post("/api/anomalie", json=riga(app, o_prod="ALTRO", allegato_id=a1["id"])).json()
    assert r2["allegato"]["id"] == a1["id"]
    # salvare la riga senza il campo lascia l'allegato com'è
    body = dict(riga(app, o_prod="CAMBIATO"), row_version=row["row_version"])
    row = op.put(f"/api/anomalie/{row['id']}", json=body).json()
    assert row["allegato"]["id"] == a1["id"]
    # un altro operatore non può collegare l'allegato di op1
    r = op2.post("/api/anomalie", json=riga(app, allegato_id=a1["id"]))
    assert r.status_code == 422 and "allegato_id" in r.json()["detail"]["errors"]
    assert op2.post("/api/anomalie", json=riga(app, allegato_id=999999)).status_code == 422
    # l'amministratore sì (correzione in Validazione), e vede l'anteprima
    assert adm.post("/api/anomalie", json=riga(app, allegato_id=a1["id"])).status_code == 201
    # sostituzione e rimozione
    a2 = upload(op, scan_jpeg).json()
    row = op.put(f"/api/anomalie/{row['id']}", json=dict(riga(app), allegato_id=a2["id"], row_version=row["row_version"])).json()
    assert row["allegato"]["id"] == a2["id"]
    row = op.put(f"/api/anomalie/{row['id']}", json=dict(riga(app), allegato_id=None, row_version=row["row_version"])).json()
    assert row["allegato"] is None
    # dopo la validazione l'operatore non può più cambiarlo
    v = adm.post("/api/admin/anomalie/validate", json={"items": [{"id": r2["id"], "row_version": r2["row_version"]}]}).json()
    r = op.put(f"/api/anomalie/{r2['id']}", json=dict(riga(app), allegato_id=None, row_version=v["items"][0]["row_version"]))
    assert r.status_code == 409


def test_operatore_vede_l_allegato_messo_dall_admin_sulla_sua_riga(op, adm, app, scan_jpeg):
    row = op.post("/api/anomalie", json=riga(app)).json()
    a = upload(adm, scan_jpeg).json()
    assert op.get(f"/api/allegati/{a['id']}").status_code == 404
    adm.put(f"/api/anomalie/{row['id']}", json=dict(riga(app), allegato_id=a["id"], row_version=row["row_version"]))
    assert op.get(f"/api/allegati/{a['id']}").status_code == 200


def test_pulizia_allegati_mai_collegati(op, app, scan_jpeg):
    vecchio = upload(op, scan_jpeg).json()
    usato = upload(op, scan_jpeg).json()
    op.post("/api/anomalie", json=riga(app, allegato_id=usato["id"]))
    ieri = (datetime.now(timezone.utc) - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with app.state.db.tx() as conn:
        conn.execute("UPDATE allegati SET created_at = ?", (ieri,))
        assert allegati.delete_orphans(conn) == 1
        ids = {r[0] for r in conn.execute("SELECT id FROM allegati")}
        assert ids == {usato["id"]}
        assert conn.execute("SELECT count(*) FROM allegati_pagine WHERE allegato_id = ?", (vecchio["id"],)).fetchone()[0] == 0


def test_pagine_salvate_cifrate_nel_database(op, app, settings, scan_jpeg):
    a = upload(op, scan_jpeg).json()
    page = op.get(f"/api/allegati/{a['id']}/pagine/1.jpg").content
    with app.state.db.read() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw = open(settings.db_path, "rb").read()
    assert page[:64] not in raw and b"JFIF" not in raw


# ------------------------------------------------------------------ invio


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.sent = []
    FakeSMTP.fail = None
    FakeSMTP.refuse = {}
    FakeSMTP.during_send = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    return FakeSMTP


def _pdf_text(data: bytes) -> list[str]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        out = []
        for i in range(len(doc)):
            tp = doc[i].get_textpage()
            out.append(tp.get_text_range())
        return out
    finally:
        doc.close()


def _crea_e_valida(op, adm, app, items):
    rows = []
    for over in items:
        r = op.post("/api/anomalie", json=riga(app, **over))
        assert r.status_code == 201, r.text
        rows.append(r.json())
    adm.post("/api/admin/anomalie/validate",
             json={"items": [{"id": a["id"], "row_version": a["row_version"]} for a in rows]})
    return rows


def test_invio_con_scansioni_nello_stesso_ordine_delle_righe(op, adm, app, smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    a_doc1 = upload(op, jpeg_bytes(documento(colore=True)), "doc1.jpg").json()
    a_doc3 = upload(op, pdf_bytes(2), "doc3.pdf").json()
    # righe: doc 1001 (2 righe, stessa scansione), doc 1002 senza scansione, doc 1003 (PDF di 2 pagine)
    _crea_e_valida(op, adm, app, [
        {"o_doc": "1001", "o_den": "PRIMO", "allegato_id": a_doc1["id"]},
        {"o_doc": "1001", "o_den": "PRIMO", "o_prod": "ALTRO PRODOTTO", "allegato_id": a_doc1["id"]},
        {"o_doc": "1002", "o_den": "SECONDO"},
        {"o_doc": "1003", "o_den": "TERZO", "allegato_id": a_doc3["id"]},
    ])
    lst = adm.get("/api/admin/invii").json()
    assert lst["pending_scansioni"]["n"] == 2 and lst["pending_scansioni"]["bytes"] == a_doc1["bytes"] + a_doc3["bytes"]
    prev = adm.get("/api/admin/invii/anteprima-scansioni.pdf")
    assert prev.status_code == 200 and prev.content.startswith(b"%PDF")
    r = adm.post("/api/admin/invii", json={"items": lst["pending"]})
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["scansioni"] == 2
    msg = smtp.sent[-1]
    att = list(msg.iter_attachments())
    assert [a.get_filename() for a in att] == [
        f"registro-anomalie-invio-{inv['anno']}-001.pdf", f"registro-anomalie-invio-{inv['anno']}-001-scansioni.pdf"]
    assert "Secondo allegato" in msg.get_body(("plain",)).get_content()
    main_txt = "\n".join(_pdf_text(att[0].get_content()))
    assert "Scansioni dei documenti: 2 nel secondo allegato" in main_txt
    pages = _pdf_text(att[1].get_content())
    # 1 pagina per il documento 1001 (N. 1, condivisa dalle due righe) + 2 pagine per il 1003 (N. 3)
    assert len(pages) == 3
    assert "N. 1" in pages[0] and "PRIMO" in pages[0] and "1001" in pages[0] and "ALTRO PRODOTTO" in pages[0]
    assert "N. 3" in pages[1] and "TERZO" in pages[1] and "pagina 1 di 2" in pages[1]
    assert "N. 3" in pages[2] and "pagina 2 di 2" in pages[2]
    # lo stesso PDF si riscarica dalla pagina Invii e parte con «Invia di nuovo»
    again = adm.get(f"/api/admin/invii/{inv['id']}/scansioni.pdf")
    assert again.status_code == 200 and len(_pdf_text(again.content)) == 3
    assert adm.post(f"/api/admin/invii/{inv['id']}/reinvia", json={}).status_code == 200
    assert len(list(smtp.sent[-1].iter_attachments())) == 2
    # gli allegati di righe inviate non vengono mai cancellati
    with app.state.db.tx() as conn:
        conn.execute("UPDATE allegati SET created_at = '2000-01-01T00:00:00Z'")
        assert allegati.delete_orphans(conn) == 0


def test_invio_senza_scansioni_un_solo_allegato(op, adm, app, smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    _crea_e_valida(op, adm, app, [{"o_doc": "2001"}])
    assert adm.get("/api/admin/invii/anteprima-scansioni.pdf").status_code == 404
    lst = adm.get("/api/admin/invii").json()
    assert adm.post("/api/admin/invii", json={"items": lst["pending"]}).status_code == 201
    assert len(list(smtp.sent[-1].iter_attachments())) == 1


def test_invio_troppo_pesante_non_parte(op, adm, app, smtp, monkeypatch, scan_jpeg):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    a = upload(op, scan_jpeg).json()
    rows = _crea_e_valida(op, adm, app, [{"allegato_id": a["id"]}])
    monkeypatch.setattr(invii, "EMAIL_MAX_BYTES", 20_000)
    lst = adm.get("/api/admin/invii").json()
    r = adm.post("/api/admin/invii", json={"items": lst["pending"]})
    assert r.status_code == 409 and "pesano" in r.json()["detail"]
    assert not smtp.sent
    assert op.get(f"/api/anomalie/{rows[0]['id']}").json()["status"] == "validata"
    assert adm.get("/api/admin/invii").json()["next_prog"] == 1


def test_rivendita_con_un_file_distinto_e_ordine_nel_pdf(op, adm, app, smtp):
    adm.put("/api/admin/settings/smtp", json=SMTP_OK)
    a_o = upload(op, jpeg_bytes(documento()), "origine.jpg").json()
    a_r = upload(op, jpeg_bytes(documento(colore=True)), "ddt-rivendita.jpg").json()
    riv = {"r_cod": "55555", "r_den": "RIVENDITORE", "r_doc": "DDT9", "r_um": "cf", "r_qta": "3", "r_prezzo": "2,50"}
    # allegato della rivendita senza rivendita: rifiutato
    r = op.post("/api/anomalie", json=riga(app, r_allegato_id=a_r["id"]))
    assert r.status_code == 422 and "r_allegato_id" in r.json()["detail"]["errors"]
    rows = _crea_e_valida(op, adm, app, [
        dict(o_doc="3001", o_den="ORIGINE", allegato_id=a_o["id"], r_allegato_id=a_r["id"], **riv),
        dict(o_doc="3002", o_den="SENZA", **riv, ),
    ])
    a = op.get(f"/api/anomalie/{rows[0]['id']}").json()
    assert a["allegato"]["id"] == a_o["id"] and a["r_allegato"]["id"] == a_r["id"]
    lst = adm.get("/api/admin/invii").json()
    sc = lst["pending_scansioni"]
    assert sc["n"] == 2 and sc["righe_senza"] == [rows[1]["id"]] and sc["rivendite_senza"] == [rows[1]["id"]]
    assert adm.post("/api/admin/invii", json={"items": lst["pending"]}).status_code == 201
    att = list(smtp.sent[-1].iter_attachments())
    pages = _pdf_text(att[1].get_content())
    # riga 1: documento di origine (N. 1), poi il DDT di rivendita (All. 2)
    assert len(pages) == 2
    assert "N. 1" in pages[0] and "ORIGINE" in pages[0]
    assert "All. 2" in pages[1] and "RIVENDITORE" in pages[1] and "DDT9" in pages[1]
    main = "\n".join(_pdf_text(att[0].get_content()))
    assert "Documenti senza scansione: N. 3\r" in main or main.count("Documenti senza scansione: N. 3\n")


def test_rivendita_svuotata_toglie_il_suo_allegato(op, app):
    a_r = upload(op, jpeg_bytes(documento()), "r.jpg").json()
    riv = {"r_cod": "55555", "r_den": "RIV", "r_um": "cf", "r_qta": "3", "r_prezzo": "2"}
    row = op.post("/api/anomalie", json=riga(app, r_allegato_id=a_r["id"], **riv)).json()
    assert row["r_allegato"]["id"] == a_r["id"]
    row = op.put(f"/api/anomalie/{row['id']}", json=dict(riga(app), row_version=row["row_version"])).json()
    assert row["r_allegato"] is None


def test_abilitazioni_per_utente(op, adm, users, scan_jpeg):
    me = op.get("/api/auth/me").json()["user"]
    assert me["scansioni"] is True and me["scansioni_file_unico"] is False
    u = adm.put(f"/api/admin/users/{users['op1']}", json={"scansioni": False}).json()
    assert u["scansioni"] is False
    r = upload(op, scan_jpeg)
    assert r.status_code == 403 and "non abilitato" in r.json()["detail"]
    u = adm.put(f"/api/admin/users/{users['op1']}", json={"scansioni": True, "scansioni_file_unico": True}).json()
    assert u["scansioni"] and u["scansioni_file_unico"]
    assert upload(op, scan_jpeg).status_code == 201


def test_ordine_scansioni_segue_i_numeri_del_pdf_principale():
    from app import reports

    rows = [
        {"id": 1, "o_codice_cliente": "1", "o_documento": "A", "allegato_id": None},
        {"id": 2, "o_codice_cliente": "1", "o_documento": "B", "allegato_id": 10},
        {"id": 3, "o_codice_cliente": "1", "o_documento": "A", "allegato_id": 11},
    ]
    nums = reports.numera_allegati(rows)
    for r in rows:
        r["o_allegato_n"], r["r_allegati_n"] = nums[r["id"]]
    # il documento A (N. 1) ha la scansione sulla riga 3: viene comunque prima del B (N. 2)
    assert [(aid, kind) for aid, kind, _ in reports.gruppi_scansioni(rows)] == [(11, "o"), (10, "o")]
    assert reports.numeri_senza_scansione(rows) == []


def test_worker_isolato_dai_file():
    import subprocess
    import sys

    code = ("from app import scan_worker as w; w._preload(); esito = w._landlock()\n"
            "try:\n    open('/etc/hostname').read(); print(esito, 'LETTO')\n"
            "except OSError:\n    print(esito, 'BLOCCATO')")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=str(allegati.APP_ROOT)).stdout.split()
    if out[0] != "ok":
        pytest.skip("Landlock non disponibile su questo kernel")
    assert out[-1] == "BLOCCATO"


def test_immagine_enorme_rifiutata_senza_esaurire_la_memoria(op):
    im = Image.new("RGB", (7000, 7000), (255, 255, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    r = upload(op, b.getvalue(), "enorme.png")
    assert r.status_code == 422 and "troppo grande" in r.json()["detail"]
