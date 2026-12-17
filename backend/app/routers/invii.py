"""Fase 3: impostazioni email, invii a FILENI (PDF A4 orizzontale) ed export Excel.

Un invio prende le righe «Validata» scelte dall'amministratore (di norma tutte quelle non
ancora inviate), assegna «Invio prog.», data, settimana ISO, mese e i numeri degli allegati,
manda l'email con il PDF e solo se l'email parte segna le righe come «Inviata».
L'email si manda fuori dal lock del database, così gli operatori possono continuare a salvare.
"""
from __future__ import annotations

import html
import json
import os
import threading
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .. import allegati, audit, mailer, reports
from ..db import Connection, utcnow
from ..deps import CurrentUser, client_ip, get_db, require_admin
from .anomalie import SELECT_ROW

router = APIRouter(prefix="/api/admin", tags=["invii"], dependencies=[Depends(require_admin)])
_send_lock = threading.Lock()
# Il visualizzatore PDF del browser non funziona con la CSP rigida delle pagine (object-src 'none')
# Tetto del peso degli allegati nell'email già codificati (base64, +37%): molti server rifiutano
# messaggi oltre 20-25 MB. Con 18 MB gli allegati grezzi possono arrivare a circa 13 MB.
EMAIL_MAX_BYTES = int(float(os.environ.get("REGISTRO_EMAIL_MAX_MB", "18")) * 1024 * 1024)


def _encoded(n: int) -> int:
    """Byte di un allegato in base64 nell'email (righe da 76 caratteri + a capo)."""
    return -(-n // 3) * 4 * 78 // 76
PDF_CSP = "default-src 'none'; object-src 'self'; img-src 'self' data: blob:; style-src 'unsafe-inline'; frame-ancestors 'none'"


# ================================================================= impostazioni SMTP


class SmtpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field("", max_length=253)
    port: int = Field(587, ge=1, le=65535)
    security: Literal["starttls", "ssl", "none"] = "starttls"
    username: str = Field("", max_length=254)
    # None = lascia invariata la password salvata; "" = cancellala
    password: Optional[str] = Field(None, max_length=512)
    from_addr: str = Field("", max_length=254)
    from_name: str = Field("Registro Anomalie", max_length=80)
    to: list[str] = Field(default_factory=list, max_length=20)
    cc: list[str] = Field(default_factory=list, max_length=20)
    subject: str = Field("Registro anomalie - invio n. {prog} del {data}", max_length=200)
    timeout: int = Field(30, ge=5, le=120)


class SmtpTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: Optional[str] = Field(None, max_length=254)


def _clean_list(items: list[str]) -> list[str]:
    out = []
    for a in items:
        a = a.strip()
        if a and a.lower() not in (x.lower() for x in out):
            out.append(a)
    return out


@router.get("/settings/smtp")
def get_smtp(db=Depends(get_db)):
    with db.read() as conn:
        return mailer.load_config(conn).public()


@router.put("/settings/smtp")
def put_smtp(body: SmtpIn, request: Request, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    with db.tx() as conn:
        cfg = mailer.load_config(conn)
        before = cfg.public()
        cfg.host = body.host.strip()
        cfg.port = body.port
        cfg.security = body.security
        cfg.username = body.username.strip()
        if body.password is not None:
            cfg.password = body.password
        cfg.from_addr = body.from_addr.strip()
        cfg.from_name = body.from_name.strip() or "Registro Anomalie"
        cfg.to = _clean_list(body.to)
        cfg.cc = _clean_list(body.cc)
        cfg.subject = body.subject.strip() or SmtpIn.model_fields["subject"].default
        cfg.timeout = body.timeout
        errors = mailer.check_config(cfg)
        if errors:
            raise HTTPException(422, detail={"message": "Impostazioni non salvate: controlla i campi evidenziati",
                                             "errors": errors})
        mailer.save_config(conn, cfg)
        b, a = audit.diff(before, cfg.public())
        if body.password is not None:
            a["password"] = "modificata"
        audit.log(conn, "smtp_modificato", user_id=admin.id, username=admin.username, entity="settings",
                  before=b, after=a, ip=client_ip(request))
    return cfg.public()


@router.post("/settings/smtp/test")
def test_smtp(body: SmtpTestIn, request: Request, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    with db.read() as conn:
        cfg = mailer.load_config(conn)
    to = [body.to.strip()] if body.to and body.to.strip() else None
    if to and not mailer.check_address(to[0]):
        raise HTTPException(422, detail={"message": "Indirizzo non valido", "errors": {"to": "Indirizzo non valido"}})
    msg = mailer.build_message(
        cfg, "Registro anomalie - email di prova",
        "Questa è un'email di prova inviata dal Registro Anomalie.\nLa configurazione SMTP funziona.",
        to=to,
    )
    try:
        refused = mailer.send(cfg, msg)
    except mailer.MailError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from None
    if refused:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Email partita, ma il server ha rifiutato: " + ", ".join(refused))
    with db.tx() as conn:
        audit.log(conn, "smtp_prova", user_id=admin.id, username=admin.username, entity="settings",
                  after={"to": to or cfg.to}, ip=client_ip(request))
    return {"ok": True, "to": to or cfg.to + cfg.cc}


# ================================================================= invii


class InvioItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    row_version: int = Field(ge=1)


class InvioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[InvioItem] = Field(min_length=1, max_length=2000)
    prog: Optional[int] = Field(None, ge=1, le=999999)


def _rows(conn: Connection, where: str, args: list[Any]) -> list[dict[str, Any]]:
    rows = conn.execute(SELECT_ROW + f" WHERE a.deleted_at IS NULL AND {where} ORDER BY a.id", args).fetchall()
    return [{k: r[k] for k in r.keys()} for r in rows]


def _next_prog(conn: Connection, anno: int) -> int:
    return conn.execute("SELECT coalesce(max(prog), 0) + 1 FROM invii WHERE anno = ?", (anno,)).fetchone()[0]


def _invio_out(r) -> dict[str, Any]:
    return {
        "id": r["id"], "anno": r["anno"], "prog": r["prog"], "data_invio": r["data_invio"],
        "settimana": r["settimana"], "mese": r["mese"], "sent_by": r["sent_by_name"],
        "recipients": json.loads(r["recipients"]), "esito": r["esito"], "created_at": r["created_at"],
        "righe": r["righe"], "scansioni": r["scansioni"], "rifiutati": json.loads(r["rifiutati"]) if r["rifiutati"] else [],
    }


def _email_for(cfg: mailer.SmtpConfig, info: reports.InvioInfo, rows: list[dict[str, Any]], pdf: bytes,
               scansioni: bytes | None = None, reinvio: bool = False):
    data = reports.fmt_date(info.data_invio)
    subject = mailer.render_subject(cfg.subject, prog=info.prog, data=data, righe=len(rows))
    if reinvio:
        subject += " (nuovo invio)"
    intro = (f"In allegato il registro anomalie, invio n. {info.prog} del {data} "
             f"(settimana {info.settimana}): {len(rows)} {'riga' if len(rows) == 1 else 'righe'}.")
    n_scan = len(reports.gruppi_scansioni(rows)) if scansioni else 0
    scan_txt = (f"Secondo allegato: {n_scan} {'scansione' if n_scan == 1 else 'scansioni'} dei documenti, nello stesso "
                "ordine delle righe (ogni pagina riporta il numero N. della riga).") if n_scan else ""
    lines = [intro] + ([scan_txt] if scan_txt else []) + [""]
    for r in rows:
        lines.append(f"{r.get('o_allegato_n') or '-'}. {r['o_codice_cliente']} {r['o_denominazione']} · doc. "
                     f"{r['o_documento']} · {reports.causale_text(r)} · {r['prodotto']} · "
                     f"{reports.fmt_num(r['o_qta_milli'], r['o_um'])}"
                     + (f" · rivendita a {r['r_codice_cliente']} {r['r_denominazione']}" if reports.has_rivendita(r) else ""))
    lines += ["", "Messaggio generato dal Registro Anomalie."]
    esc = html.escape
    trs = "".join(
        "<tr>" + "".join(f"<td style=\"padding:3px 8px;border-bottom:1px solid #ddd\">{esc(str(v))}</td>" for v in (
            r.get("o_allegato_n") or "", r["o_codice_cliente"], r["o_denominazione"], r["o_documento"],
            reports.causale_text(r), r["prodotto"], reports.fmt_num(r["o_qta_milli"], r["o_um"]),
            (f"{r['r_codice_cliente']} {r['r_denominazione']}" if reports.has_rivendita(r) else ""),
        )) + "</tr>"
        for r in rows
    )
    ths = "".join(f"<th style=\"text-align:left;padding:3px 8px;background:#FFFF00;color:#7A0000\">{h}</th>" for h in (
        "N.", "Cliente", "Denominazione", "Documento", "Causale", "Prodotto", "Q.tà", "Rivendita"))
    body_html = (f"<p style=\"font-family:Calibri,Arial,sans-serif\">{esc(intro)}"
                 + (f"<br>{esc(scan_txt)}" if scan_txt else "") + "</p>"
                 f"<table style=\"border-collapse:collapse;font-family:Calibri,Arial,sans-serif;font-size:13px\">"
                 f"<thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table>"
                 f"<p style=\"font-family:Calibri,Arial,sans-serif;color:#666;font-size:12px\">"
                 f"Messaggio generato dal Registro Anomalie.</p>")
    name = f"registro-anomalie-invio-{info.anno}-{info.prog:03d}.pdf"
    files = [(name, pdf, "application/pdf")]
    if scansioni:
        files.append((reports.nome_pdf_allegati(info), scansioni, "application/pdf"))
    return mailer.build_message(cfg, subject, "\n".join(lines), body_html, files)


def _scansioni_pdf(conn: Connection, info: reports.InvioInfo, rows: list[dict[str, Any]],
                   anteprima: bool = False) -> bytes | None:
    return reports.build_allegati_pdf(info, rows, lambda aid: allegati.pages_of(conn, aid), anteprima=anteprima)


def _too_big(total: int) -> HTTPException:
    mb = lambda n: f"{n / (1024 * 1024):.1f}".replace(".", ",")
    return HTTPException(status.HTTP_409_CONFLICT, detail=(
        f"Invio non eseguito: nell'email gli allegati pesano circa {mb(total)} MB, oltre il limite di "
        f"{mb(EMAIL_MAX_BYTES)} MB accettato da molti server di posta. Invia le righe in due volte "
        "(rimanda in correzione una parte delle righe e inviale nel prossimo invio)."))


def _precheck_size(conn: Connection, ids: list[int]) -> None:
    """Prima di costruire il PDF delle scansioni (memoria): peso delle scansioni dal database."""
    ph = ",".join("?" * len(ids))
    raw = conn.execute(
        f"SELECT coalesce(sum(bytes_salvati), 0) FROM allegati WHERE id IN (SELECT allegato_id FROM anomalie"
        f" WHERE id IN ({ph}) UNION SELECT r_allegato_id FROM anomalie WHERE id IN ({ph}))", ids + ids).fetchone()[0]
    if _encoded(raw) > EMAIL_MAX_BYTES:
        raise _too_big(_encoded(raw))


def _check_size(pdf: bytes, scansioni: bytes | None) -> None:
    total = _encoded(len(pdf)) + _encoded(len(scansioni or b""))
    if total > EMAIL_MAX_BYTES:
        raise _too_big(total)


@router.get("/invii")
def list_invii(anno: Optional[int] = Query(None, ge=2000, le=2100), db=Depends(get_db)):
    today = date.today()
    with db.read() as conn:
        where, args = ("WHERE i.anno = ?", [anno]) if anno else ("", [])
        rows = conn.execute(_INVIO_SELECT + f" {where} ORDER BY i.anno DESC, i.prog DESC", args).fetchall()
        pending = _rows(conn, "a.status = 'validata'", [])
        cfg = mailer.load_config(conn)
        scan = conn.execute(
            "SELECT count(*), coalesce(sum(bytes_salvati), 0) FROM allegati WHERE id IN"
            " (SELECT allegato_id FROM anomalie WHERE status = 'validata' AND deleted_at IS NULL"
            "  UNION SELECT r_allegato_id FROM anomalie WHERE status = 'validata' AND deleted_at IS NULL)").fetchone()
        mancanti = reports.scansioni_mancanti(pending)
        listino = conn.execute(
            "SELECT count(*) FROM anomalie WHERE deleted_at IS NULL AND r_prezzo_listino = 1"
            " AND status IN ('da_validare', 'da_correggere')").fetchone()[0]
        return {
            "items": [_invio_out(r) for r in rows],
            "pending": [{"id": r["id"], "row_version": r["row_version"]} for r in pending],
            "next_prog": _next_prog(conn, today.year),
            "pending_scansioni": {"n": scan[0], "bytes": scan[1], "righe_senza": mancanti["origine"],
                                  "rivendite_senza": mancanti["rivendita"]},
            # righe ancora da validare con il prezzo della rivendita «listino»
            "listino_da_prezzare": listino,
            "email_max_bytes": EMAIL_MAX_BYTES,
            # stesso tetto in byte delle scansioni salvate (prima della codifica base64)
            "email_max_raw_bytes": EMAIL_MAX_BYTES * 76 * 3 // (78 * 4),
            "anno": today.year,
            "smtp_ready": cfg.ready,
            "recipients": cfg.to + cfg.cc,
        }


@router.get("/invii/anteprima.pdf")
def anteprima_pdf(prog: Optional[int] = Query(None, ge=1, le=999999), db=Depends(get_db)):
    today = date.today()
    with db.read() as conn:
        rows = _rows(conn, "a.status = 'validata'", [])
        info = reports.invio_info(prog or _next_prog(conn, today.year), today)
    nums = reports.numera_allegati(rows)
    for r in rows:
        r["o_allegato_n"], r["r_allegati_n"] = nums[r["id"]]
    pdf = reports.build_pdf(info, rows, anteprima=True)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="anteprima-invio-{info.prog}.pdf"',
                             "Cache-Control": "no-store", "Content-Security-Policy": PDF_CSP})


@router.get("/invii/anteprima-scansioni.pdf")
def anteprima_scansioni_pdf(prog: Optional[int] = Query(None, ge=1, le=999999), db=Depends(get_db)):
    today = date.today()
    with db.read() as conn:
        rows = _rows(conn, "a.status = 'validata'", [])
        info = reports.invio_info(prog or _next_prog(conn, today.year), today)
        nums = reports.numera_allegati(rows)
        for r in rows:
            r["o_allegato_n"], r["r_allegati_n"] = nums[r["id"]]
        pdf = _scansioni_pdf(conn, info, rows, anteprima=True)
    if pdf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Nessuna scansione nelle righe validate")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="anteprima-scansioni-invio-{info.prog}.pdf"',
                             "Cache-Control": "no-store", "Content-Security-Policy": PDF_CSP})


_INVIO_SELECT = ("SELECT i.id, i.anno, i.prog, i.data_invio, i.settimana, i.mese, i.recipients, i.esito, i.created_at,"
                 " i.rifiutati, u.display_name AS sent_by_name,"
                 " (SELECT count(*) FROM anomalie a WHERE a.invio_id = i.id AND a.deleted_at IS NULL) AS righe,"
                 " (SELECT count(*) FROM (SELECT a.allegato_id AS x FROM anomalie a WHERE a.invio_id = i.id"
                 " AND a.deleted_at IS NULL UNION SELECT a.r_allegato_id FROM anomalie a WHERE a.invio_id = i.id"
                 " AND a.deleted_at IS NULL) WHERE x IS NOT NULL) AS scansioni"
                 " FROM invii i JOIN users u ON u.id = i.sent_by")


@router.post("/invii", status_code=status.HTTP_201_CREATED)
def create_invio(body: InvioIn, request: Request, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Invio in tre passi, senza tenere il lock del database durante l'email:

    1. prenotazione (transazione): controlla le versioni delle righe, registra l'invio «in_corso»
       e segna le righe «inviata» (da qui nessuno può più modificarle, correggerle o cancellarle);
    2. email con il PDF;
    3. esito: «inviato»; se l'email non è partita la prenotazione viene annullata e le righe
       tornano «validata».
    """
    ids = [it.id for it in body.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, detail="Righe duplicate nella richiesta")
    if not _send_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Un invio è già in corso: attendi che finisca")
    try:
        today = date.today()
        versions = {it.id: it.row_version for it in body.items}
        with db.read() as conn:
            cfg = mailer.load_config(conn)
        if not cfg.ready:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="Configura prima server SMTP, mittente e destinatari (Amministrazione › Email)")

        # 1) prenotazione
        now = utcnow()
        with db.tx() as conn:
            ph = ",".join("?" * len(ids))
            rows = _rows(conn, f"a.id IN ({ph})", ids)
            found = {r["id"]: r for r in rows}
            problems = {}
            for rid in ids:
                r = found.get(rid)
                if r is None:
                    problems[rid] = "non trovata"
                elif r["status"] != "validata":
                    problems[rid] = f"stato {r['status']}"
                elif r.get("r_prezzo_listino"):
                    problems[rid] = "prezzo rivendita «listino»"
                elif r["row_version"] != versions[rid]:
                    problems[rid] = "modificata nel frattempo"
            if problems:
                raise HTTPException(status.HTTP_409_CONFLICT, detail={
                    "message": "Invio non eseguito: alcune righe sono cambiate. Ricarica l'elenco e riprova.",
                    "rows": {str(k): v for k, v in problems.items()},
                })
            prog = body.prog or _next_prog(conn, today.year)
            if conn.execute("SELECT 1 FROM invii WHERE anno = ? AND prog = ?", (today.year, prog)).fetchone():
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    detail=f"Invio prog. {prog} del {today.year} esiste già: scegli un altro numero")
            _precheck_size(conn, ids)
            info = reports.invio_info(prog, today)
            nums = reports.numera_allegati(rows)
            for r in rows:
                r["o_allegato_n"], r["r_allegati_n"] = nums[r["id"]]
            pdf = reports.build_pdf(info, rows)
            scansioni = _scansioni_pdf(conn, info, rows)
            _check_size(pdf, scansioni)
            msg = _email_for(cfg, info, rows, pdf, scansioni)
            cur = conn.execute(
                "INSERT INTO invii (anno, prog, data_invio, settimana, mese, sent_by, recipients,"
                " smtp_message_id, esito, created_at, pdf) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_corso', ?, ?)",
                (info.anno, info.prog, info.data_invio, info.settimana, info.mese, admin.id,
                 json.dumps(cfg.to + cfg.cc), msg["Message-ID"], now, pdf),
            )
            invio_id = cur.lastrowid
            for r in rows:
                o_n, r_n = nums[r["id"]]
                conn.execute(
                    "UPDATE anomalie SET status = 'inviata', invio_id = ?, o_allegato_n = ?, r_allegati_n = ?,"
                    " correction_note = NULL, updated_by = ?, updated_at = ?, row_version = row_version + 1"
                    " WHERE id = ?",
                    (invio_id, o_n, r_n, admin.id, now, r["id"]),
                )

        # 2) email, fuori dal lock del database
        try:
            refused = mailer.send(cfg, msg)
        except mailer.MailError as exc:
            # 3a) annullamento della prenotazione
            with db.tx() as conn:
                conn.execute(
                    "UPDATE anomalie SET status = 'validata', invio_id = NULL, o_allegato_n = NULL,"
                    " r_allegati_n = NULL, updated_by = ?, updated_at = ?, row_version = row_version + 1"
                    " WHERE invio_id = ?", (admin.id, utcnow(), invio_id))
                conn.execute("DELETE FROM invii WHERE id = ?", (invio_id,))
                audit.log(conn, "invio_fallito", user_id=admin.id, username=admin.username, entity="invii",
                          after={"prog": prog, "righe": ids, "errore": str(exc)}, ip=client_ip(request))
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                detail=f"Email non inviata, nessuna riga segnata come inviata. {exc}") from None

        # 3b) esito
        with db.tx() as conn:
            conn.execute("UPDATE invii SET esito = ?, rifiutati = ? WHERE id = ?",
                         ("inviato_parziale" if refused else "inviato", json.dumps(refused) if refused else None,
                          invio_id))
            audit.log(conn, "invio_eseguito", user_id=admin.id, username=admin.username, entity="invii",
                      entity_id=invio_id, after={"prog": prog, "righe": ids, "destinatari": cfg.to + cfg.cc,
                                                 "rifiutati": refused}, ip=client_ip(request))
            out = conn.execute(_INVIO_SELECT + " WHERE i.id = ?", (invio_id,)).fetchone()
        return _invio_out(out)
    finally:
        _send_lock.release()


def _load_invio(conn: Connection, invio_id: int):
    inv = conn.execute("SELECT * FROM invii WHERE id = ?", (invio_id,)).fetchone()
    if inv is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Invio non trovato")
    info = reports.InvioInfo(prog=inv["prog"], anno=inv["anno"], data_invio=inv["data_invio"],
                             settimana=inv["settimana"], mese=inv["mese"])
    return inv, info, _rows(conn, "a.invio_id = ?", [invio_id])


def _sent_pdf(inv, info, rows) -> bytes:
    """Il PDF così come è stato inviato; per invii più vecchi della colonna, ricostruito."""
    return bytes(inv["pdf"]) if inv["pdf"] else reports.build_pdf(info, rows)


@router.get("/invii/{invio_id}/pdf")
def invio_pdf(invio_id: int, db=Depends(get_db)):
    with db.read() as conn:
        inv, info, rows = _load_invio(conn, invio_id)
    pdf = _sent_pdf(inv, info, rows)
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="registro-anomalie-invio-{info.anno}-{info.prog:03d}.pdf"',
        "Cache-Control": "no-store", "Content-Security-Policy": PDF_CSP})


@router.get("/invii/{invio_id}/scansioni.pdf")
def invio_scansioni_pdf(invio_id: int, db=Depends(get_db)):
    with db.read() as conn:
        inv, info, rows = _load_invio(conn, invio_id)
        pdf = _scansioni_pdf(conn, info, rows)
    if pdf is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Questo invio non ha scansioni")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="{reports.nome_pdf_allegati(info)}"',
        "Cache-Control": "no-store", "Content-Security-Policy": PDF_CSP})


@router.post("/invii/{invio_id}/reinvia")
def reinvia(invio_id: int, request: Request, admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Manda di nuovo l'email di un invio già registrato (stesso «Invio prog.»)."""
    if not _send_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Un invio è già in corso: attendi che finisca")
    try:
        with db.read() as conn:
            cfg = mailer.load_config(conn)
            inv, info, rows = _load_invio(conn, invio_id)
            if rows:
                _precheck_size(conn, [r["id"] for r in rows])
            scansioni = _scansioni_pdf(conn, info, rows)
        if not rows:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Questo invio non ha righe")
        if inv["esito"] == "in_corso":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Questo invio è ancora in corso")
        pdf = _sent_pdf(inv, info, rows)
        _check_size(pdf, scansioni)
        msg = _email_for(cfg, info, rows, pdf, scansioni, reinvio=True)
        try:
            refused = mailer.send(cfg, msg)
        except mailer.MailError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from None
        with db.tx() as conn:
            audit.log(conn, "invio_ripetuto", user_id=admin.id, username=admin.username, entity="invii",
                      entity_id=invio_id, after={"prog": info.prog, "destinatari": cfg.to + cfg.cc},
                      ip=client_ip(request))
        return {"ok": True, "to": cfg.to + cfg.cc, "rifiutati": refused}
    finally:
        _send_lock.release()


# ================================================================= export Excel


@router.get("/export.xlsx")
def export_xlsx(
    request: Request,
    anno: Optional[int] = Query(None, ge=2000, le=2100),
    invio_prog: Optional[int] = Query(None, ge=1),
    stato: Literal["inviate", "tutte"] = "inviate",
    admin: CurrentUser = Depends(require_admin),
    db=Depends(get_db),
):
    where, args = ["1 = 1"], []
    if stato == "inviate":
        where.append("a.status = 'inviata'")
    if anno is not None:
        where.append("(CASE WHEN i.id IS NOT NULL THEN i.anno ELSE CAST(substr(a.created_at, 1, 4) AS INTEGER) END) = ?")
        args.append(anno)
    if invio_prog is not None:
        where.append("i.prog = ?")
        args.append(invio_prog)
    with db.read() as conn:
        rows = conn.execute(
            SELECT_ROW + " WHERE a.deleted_at IS NULL AND " + " AND ".join(where)
            + " ORDER BY (i.id IS NULL), i.anno, i.prog, a.o_allegato_n, a.id", args).fetchall()
        rows = [{k: r[k] for k in r.keys()} for r in rows]
    data = reports.build_xlsx(rows)
    with db.tx() as conn:
        audit.log(conn, "export_excel", user_id=admin.id, username=admin.username, entity="anomalie",
                  after={"anno": anno, "invio_prog": invio_prog, "stato": stato, "righe": len(rows)},
                  ip=client_ip(request))
    name = f"REGISTRO ANOMALIE {anno or date.today().year}" + (f" invio {invio_prog}" if invio_prog else "") + ".xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
