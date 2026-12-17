"""Righe del registro: elenco, inserimento, modifica, cancellazione logica.

Comportamento allineato al mockup della pagina di inserimento:
* una riga si salva solo completa e valida (POST/PUT con la riga intera); nessuna riga
  parziale entra nel registro;
* appena salvata la riga è «Da validare»; se l'amministratore chiede una correzione è
  «Da correggere» e, quando l'operatore la salva corretta, torna «Da validare»;
* «Validata» e «Inviata» sono in sola lettura per l'operatore.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import allegati, audit
from ..db import Connection, utcnow
from ..deps import CurrentUser, client_ip, current_user, get_db
from ..validation import Causale, row_to_api, validate_anomalia

router = APIRouter(prefix="/api/anomalie", tags=["anomalie"])

STATUSES = ("da_validare", "da_correggere", "validata", "inviata")
OPERATOR_EDITABLE = ("da_validare", "da_correggere")

_Str = Optional[str]


class AnomaliaIn(BaseModel):
    """Riga completa così come la salva la griglia. I numeri arrivano come testo
    (virgola o punto decimale) per non perdere precisione."""

    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    o_cod: _Str = Field(None, max_length=200)
    o_den: _Str = Field(None, max_length=500)
    o_doc: _Str = Field(None, max_length=200)
    o_data: _Str = Field(None, max_length=20)
    causale_id: Optional[int] = None
    causale_value: _Str = Field(None, max_length=30)
    o_prod: _Str = Field(None, max_length=500)
    o_um: _Str = Field(None, max_length=10)
    o_qta: _Str = Field(None, max_length=30)
    r_cod: _Str = Field(None, max_length=200)
    r_den: _Str = Field(None, max_length=500)
    r_doc: _Str = Field(None, max_length=200)
    r_data: _Str = Field(None, max_length=20)
    r_um: _Str = Field(None, max_length=10)
    r_qta: _Str = Field(None, max_length=30)
    r_prezzo: _Str = Field(None, max_length=30)
    r_sconto: _Str = Field(None, max_length=30)
    note: _Str = Field(None, max_length=1000)
    ddt_n: _Str = Field(None, max_length=200)
    ddt_firm: _Str = Field(None, max_length=10)
    # Scansione del documento («Allegato PTF»): id restituito da POST /api/allegati.
    # Assente dalla richiesta = allegato invariato; null = nessun allegato.
    allegato_id: Optional[int] = Field(None, ge=1)
    # Scansione del documento di rivendita (colonna AA): un file distinto
    r_allegato_id: Optional[int] = Field(None, ge=1)

    @field_validator("causale_id", mode="before")
    @classmethod
    def _empty_causale(cls, v: Any) -> Any:
        return None if v == "" else v


class AnomaliaUpdate(AnomaliaIn):
    row_version: int = Field(ge=1)


# ---------------------------------------------------------------- query condivise

SELECT_ROW = """
SELECT a.*, u.display_name AS created_by_name,
       c.label AS causale_label, c.value_kind AS causale_value_kind,
       i.data_invio AS data_invio, i.prog AS invio_prog, i.settimana AS settimana, i.mese AS mese,
       al.nome AS allegato_nome, al.pagine AS allegato_pagine, al.bytes_salvati AS allegato_bytes,
       al.bytes_originale AS allegato_bytes_originale,
       ar.nome AS r_allegato_nome, ar.pagine AS r_allegato_pagine, ar.bytes_salvati AS r_allegato_bytes,
       ar.bytes_originale AS r_allegato_bytes_originale
FROM anomalie a
JOIN users u ON u.id = a.created_by
JOIN causali c ON c.id = a.causale_id
LEFT JOIN invii i ON i.id = a.invio_id
LEFT JOIN allegati al ON al.id = a.allegato_id
LEFT JOIN allegati ar ON ar.id = a.r_allegato_id
"""


def fetch_row(conn: Connection, anomalia_id: int) -> dict[str, Any] | None:
    row = conn.execute(SELECT_ROW + " WHERE a.id = ? AND a.deleted_at IS NULL", (anomalia_id,)).fetchone()
    return {k: row[k] for k in row.keys()} if row else None


def get_visible_row(conn: Connection, user: CurrentUser, anomalia_id: int) -> dict[str, Any]:
    """Riga visibile all'utente: l'operatore vede solo le proprie (404 sulle altre)."""
    row = fetch_row(conn, anomalia_id)
    if row is None or (not user.is_admin and row["created_by"] != user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Riga non trovata")
    return row


def load_causale(conn: Connection, causale_id: int | None) -> Causale | None:
    if causale_id is None:
        return None
    r = conn.execute("SELECT * FROM causali WHERE id = ?", (causale_id,)).fetchone()
    if r is None:
        return None
    return Causale(r["id"], r["label"], r["value_kind"], bool(r["richiede_rivendita"]), bool(r["active"]))


def validation_error(errors: dict[str, str]) -> HTTPException:
    n = len(errors)
    msg = (
        f"Riga non salvata: {n} {'campo da sistemare' if n == 1 else 'campi da sistemare'}. "
        "Nessuna riga parziale viene registrata."
    )
    return HTTPException(422, detail={"message": msg, "errors": errors})


def check_and_clean(conn: Connection, body: AnomaliaIn, user: CurrentUser,
                    current: dict[str, Any] | None = None) -> dict[str, Any]:
    data = body.model_dump()
    current_causale_id = current["causale_id"] if current else None
    causale = load_causale(conn, body.causale_id)
    # Una causale disattivata resta valida solo sulle righe che già la usavano
    if causale is not None and not causale.active and causale.id != current_causale_id:
        causale = None
    clean, errors = validate_anomalia(data, causale)
    for field in ("allegato_id", "r_allegato_id"):
        if field not in body.model_fields_set:
            continue  # campo assente: allegato invariato
        aid = getattr(body, field)
        # l'allegato già collegato alla riga resta valido; uno nuovo deve essere visibile all'utente
        if aid is not None and not (current and aid in (current.get("allegato_id"), current.get("r_allegato_id"))) \
                and not allegati.visible(conn, user, aid):
            errors[field] = "Allegato non trovato: caricalo di nuovo"
        clean[field] = aid
    riv = clean.get("r_codice_cliente") or clean.get("r_denominazione")
    if not riv:
        if "r_allegato_id" in body.model_fields_set and body.r_allegato_id is not None:
            errors["r_allegato_id"] = "Allegato della rivendita senza rivendita: compila prima il cliente della rivendita"
        elif current and current.get("r_allegato_id") is not None:
            clean["r_allegato_id"] = None  # rivendita svuotata: il suo allegato non serve più
    if errors:
        raise validation_error(errors)
    return clean


def list_rows(
    conn: Connection,
    *,
    created_by: int | None,
    statuses: list[str] | None,
    anno: int | None,
    invio_prog: int | None,
    data_da: str | None,
    data_a: str | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    where = ["a.deleted_at IS NULL"]
    args: list[Any] = []
    if created_by is not None:
        where.append("a.created_by = ?")
        args.append(created_by)
    if invio_prog is not None:
        where.append("i.prog = ?")
        args.append(invio_prog)
    if anno is not None:
        where.append("(CASE WHEN i.id IS NOT NULL THEN i.anno ELSE CAST(substr(a.created_at, 1, 4) AS INTEGER) END) = ?")
        args.append(anno)
    if data_da:
        where.append("a.o_data >= ?")
        args.append(data_da)
    if data_a:
        where.append("a.o_data <= ?")
        args.append(data_a)
    base_where = " AND ".join(where)

    counts = {s: 0 for s in STATUSES}
    for r in conn.execute(
        "SELECT a.status, count(*) FROM anomalie a LEFT JOIN invii i ON i.id = a.invio_id"
        f" WHERE {base_where} GROUP BY a.status",
        args,
    ):
        counts[r[0]] = r[1]

    full_where, full_args = base_where, list(args)
    if statuses:
        full_where += f" AND a.status IN ({','.join('?' * len(statuses))})"
        full_args += statuses
    total = conn.execute(
        f"SELECT count(*) FROM anomalie a LEFT JOIN invii i ON i.id = a.invio_id WHERE {full_where}",
        full_args,
    ).fetchone()[0]
    rows = conn.execute(
        SELECT_ROW + f" WHERE {full_where} ORDER BY a.id LIMIT ? OFFSET ?",
        full_args + [limit, offset],
    ).fetchall()
    return {
        "items": [row_to_api({k: r[k] for k in r.keys()}) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "counts": counts,
    }


def parse_statuses(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    out = [s.strip() for s in raw.split(",") if s.strip()]
    bad = [s for s in out if s not in STATUSES]
    if bad:
        raise HTTPException(422, detail=f"Stato non valido: {', '.join(bad)}")
    return out


def _iso_date(raw: str | None, name: str) -> str | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        raise HTTPException(422, detail=f"{name}: data non valida (AAAA-MM-GG)") from None


# ---------------------------------------------------------------- rotte


@router.get("")
def list_anomalie(
    user: CurrentUser = Depends(current_user),
    db=Depends(get_db),
    status_: Optional[str] = Query(None, alias="status", description="Uno o più stati separati da virgola"),
    created_by: Optional[int] = Query(None, description="Solo admin: filtra per operatore"),
    anno: Optional[int] = Query(None, ge=2000, le=2100),
    invio_prog: Optional[int] = Query(None, ge=1),
    data_da: Optional[str] = Query(None, description="Data documento da (AAAA-MM-GG)"),
    data_a: Optional[str] = Query(None, description="Data documento a (AAAA-MM-GG)"),
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
):
    """L'operatore vede solo le proprie righe; l'amministratore tutte, con filtri."""
    owner = created_by if user.is_admin else user.id
    with db.read() as conn:
        return list_rows(
            conn,
            created_by=owner,
            statuses=parse_statuses(status_),
            anno=anno,
            invio_prog=invio_prog,
            data_da=_iso_date(data_da, "data_da"),
            data_a=_iso_date(data_a, "data_a"),
            limit=limit,
            offset=offset,
        )


@router.get("/{anomalia_id}")
def get_anomalia(anomalia_id: int, user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.read() as conn:
        return row_to_api(get_visible_row(conn, user, anomalia_id))


@router.post("", status_code=status.HTTP_201_CREATED)
def create_anomalia(body: AnomaliaIn, request: Request,
                    user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.tx() as conn:
        clean = check_and_clean(conn, body, user)
        now = utcnow()
        clean.update(created_by=user.id, created_at=now, updated_by=user.id, updated_at=now,
                     status="da_validare", row_version=1)
        cols = list(clean)
        cur = conn.execute(
            f"INSERT INTO anomalie ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [clean[c] for c in cols],
        )
        row = fetch_row(conn, cur.lastrowid)
        out = row_to_api(row)
        audit.log(conn, "anomalia_creata", user_id=user.id, username=user.username,
                  entity="anomalie", entity_id=row["id"], after=out, ip=client_ip(request))
    return out


@router.put("/{anomalia_id}")
def update_anomalia(anomalia_id: int, body: AnomaliaUpdate, request: Request,
                    user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.tx() as conn:
        row = get_visible_row(conn, user, anomalia_id)
        if row["status"] == "inviata" or (not user.is_admin and row["status"] not in OPERATOR_EDITABLE):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="La riga è già validata o inviata: non è più modificabile")
        if body.row_version != row["row_version"]:
            raise HTTPException(status.HTTP_409_CONFLICT, detail={
                "message": "La riga è stata modificata da un altro utente: ricarica i dati",
                "current": row_to_api(row),
            })
        clean = check_and_clean(conn, body, user, current=row)
        before = row_to_api(row)
        new_status = row["status"]
        note = row["correction_note"]
        if not user.is_admin:
            # Salvata dall'operatore: torna (o resta) all'amministratore per la validazione
            new_status, note = "da_validare", None
        if new_status == "validata" and clean.get("r_prezzo_listino"):
            # Una riga validata deve avere il prezzo vero: «listino» solo prima della validazione
            raise validation_error({"r_prezzo": "Riga già validata: serve il prezzo in euro, «listino» non è ammesso"})
        clean.update(status=new_status, correction_note=note, updated_by=user.id,
                     updated_at=utcnow(), row_version=row["row_version"] + 1)
        sets = ", ".join(f"{c} = ?" for c in clean)
        conn.execute(f"UPDATE anomalie SET {sets} WHERE id = ?", [*clean.values(), anomalia_id])
        out = row_to_api(fetch_row(conn, anomalia_id))
        b, a = audit.diff(before, out)
        audit.log(conn, "anomalia_modificata", user_id=user.id, username=user.username,
                  entity="anomalie", entity_id=anomalia_id, before=b, after=a, ip=client_ip(request))
    return out


@router.delete("/{anomalia_id}")
def delete_anomalia(anomalia_id: int, request: Request,
                    row_version: Optional[int] = Query(None, ge=1),
                    user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.tx() as conn:
        row = get_visible_row(conn, user, anomalia_id)
        if row["status"] == "inviata" or (not user.is_admin and row["status"] not in OPERATOR_EDITABLE):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="La riga è già validata o inviata: non si può cancellare")
        if row_version is not None and row_version != row["row_version"]:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="La riga è stata modificata da un altro utente: ricarica i dati")
        now = utcnow()
        conn.execute(
            "UPDATE anomalie SET deleted_at = ?, deleted_by = ?, updated_at = ?, updated_by = ?,"
            " row_version = row_version + 1 WHERE id = ?",
            (now, user.id, now, user.id, anomalia_id),
        )
        audit.log(conn, "anomalia_cancellata", user_id=user.id, username=user.username,
                  entity="anomalie", entity_id=anomalia_id, before=row_to_api(row), ip=client_ip(request))
    return {"ok": True}

