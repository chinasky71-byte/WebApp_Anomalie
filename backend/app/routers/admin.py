"""Rotte riservate all'amministratore. Il controllo del ruolo è a livello di router:
nessuna rotta sotto /api/admin può dimenticarlo."""
from __future__ import annotations

import re
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from .. import audit
from ..db import IntegrityError, utcnow
from ..deps import CurrentUser, client_ip, get_db, get_passwords, require_admin
from ..security import delete_user_sessions
from ..validation import LISTINO_BLOCCO, row_to_api
from .anomalie import fetch_row
from .causali import causale_out

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

_USERNAME = r"^[A-Za-z0-9._-]{3,40}$"


# ================================================================= validazione righe


class ValidateItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    row_version: int = Field(ge=1)


class ValidateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ValidateItem] = Field(min_length=1, max_length=1000)


class CorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=500)
    row_version: int = Field(ge=1)


@router.post("/anomalie/validate")
def validate_rows(body: ValidateIn, request: Request,
                  admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Valida un gruppo di righe, tutto o niente. Ogni riga deve essere ancora nella
    versione vista dall'amministratore (row_version)."""
    ids = [it.id for it in body.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, detail="Righe duplicate nella richiesta")
    problems: dict[int, str] = {}
    with db.tx() as conn:
        rows = {}
        for it in body.items:
            row = fetch_row(conn, it.id)
            if row is None:
                problems[it.id] = "non trovata"
            elif row["status"] not in ("da_validare", "da_correggere"):
                problems[it.id] = f"stato {row['status']}"
            elif row["row_version"] != it.row_version:
                problems[it.id] = "modificata nel frattempo"
            elif row["r_prezzo_listino"]:
                problems[it.id] = LISTINO_BLOCCO
            else:
                rows[it.id] = row
        if problems:
            raise HTTPException(status.HTTP_409_CONFLICT, detail={
                "message": "Nessuna riga validata: alcune righe non sono validabili",
                "listino": [k for k, v in problems.items() if v == LISTINO_BLOCCO],
                "rows": {str(k): v for k, v in problems.items()},
            })
        now = utcnow()
        out = []
        for rid, row in rows.items():
            conn.execute(
                "UPDATE anomalie SET status = 'validata', correction_note = NULL, validated_by = ?,"
                " validated_at = ?, updated_by = ?, updated_at = ?, row_version = row_version + 1"
                " WHERE id = ?",
                (admin.id, now, admin.id, now, rid),
            )
            audit.log(conn, "anomalia_validata", user_id=admin.id, username=admin.username,
                      entity="anomalie", entity_id=rid, before={"status": row["status"]},
                      after={"status": "validata"}, ip=client_ip(request))
            out.append(row_to_api(fetch_row(conn, rid)))
    return {"items": out}


@router.post("/anomalie/{anomalia_id}/request-correction")
def request_correction(anomalia_id: int, body: CorrectionIn, request: Request,
                       admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Rimanda la riga all'operatore con una nota: diventa «Da correggere»."""
    note = body.note.strip()
    if not note:
        raise HTTPException(422, detail="La nota per l'operatore è obbligatoria")
    with db.tx() as conn:
        row = fetch_row(conn, anomalia_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Riga non trovata")
        if row["status"] not in ("da_validare", "validata", "da_correggere"):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Una riga inviata non si può rimandare in correzione")
        if row["row_version"] != body.row_version:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="La riga è stata modificata nel frattempo: ricarica i dati")
        now = utcnow()
        conn.execute(
            "UPDATE anomalie SET status = 'da_correggere', correction_note = ?, validated_by = NULL,"
            " validated_at = NULL, updated_by = ?, updated_at = ?, row_version = row_version + 1"
            " WHERE id = ?",
            (note, admin.id, now, anomalia_id),
        )
        audit.log(conn, "correzione_richiesta", user_id=admin.id, username=admin.username,
                  entity="anomalie", entity_id=anomalia_id,
                  before={"status": row["status"]}, after={"status": "da_correggere", "note": note},
                  ip=client_ip(request))
        return row_to_api(fetch_row(conn, anomalia_id))


# ================================================================= utenti


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=_USERNAME)
    display_name: str = Field(min_length=1, max_length=60)
    role: Literal["operatore", "admin"] = "operatore"
    password: str = Field(min_length=1, max_length=256)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: Optional[str] = Field(None, pattern=_USERNAME)
    display_name: Optional[str] = Field(None, min_length=1, max_length=60)
    role: Optional[Literal["operatore", "admin"]] = None
    active: Optional[bool] = None
    scansioni: Optional[bool] = None
    scansioni_file_unico: Optional[bool] = None


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str = Field(min_length=1, max_length=256)


def _user_out(r) -> dict:
    return {
        "id": r["id"], "username": r["username"], "display_name": r["display_name"],
        "role": r["role"], "active": bool(r["active"]),
        "must_change_password": bool(r["must_change_password"]),
        "scansioni": bool(r["scansioni"]), "scansioni_file_unico": bool(r["scansioni_file_unico"]),
        "created_at": r["created_at"], "updated_at": r["updated_at"], "last_login_at": r["last_login_at"],
    }


@router.get("/users")
def list_users(db=Depends(get_db)):
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY role DESC, display_name").fetchall()
    return {"items": [_user_out(r) for r in rows]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, request: Request, admin: CurrentUser = Depends(require_admin),
                db=Depends(get_db), pw=Depends(get_passwords)):
    err = pw.policy_error(body.password, body.username)
    if err:
        raise HTTPException(422, detail={"message": err, "errors": {"password": err}})
    pw_hash = pw.hash(body.password)
    now = utcnow()
    with db.tx() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, role, display_name, active,"
                " must_change_password, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 1, ?, ?)",
                (body.username, pw_hash, body.role, body.display_name.strip(), now, now),
            )
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Nome utente già in uso") from None
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        out = _user_out(row)
        audit.log(conn, "utente_creato", user_id=admin.id, username=admin.username,
                  entity="users", entity_id=row["id"], after=out, ip=client_ip(request))
    return out


def _active_admins(conn) -> int:
    return conn.execute("SELECT count(*) FROM users WHERE role = 'admin' AND active = 1").fetchone()[0]


@router.put("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, request: Request,
                admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    changes = body.model_dump(exclude_none=True)
    if "display_name" in changes:
        changes["display_name"] = changes["display_name"].strip()
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Utente non trovato")
        before = _user_out(row)
        loses_admin = row["role"] == "admin" and row["active"] and (
            changes.get("role") == "operatore" or changes.get("active") is False
        )
        if loses_admin and _active_admins(conn) <= 1:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="Deve restare almeno un amministratore attivo")
        if not changes:
            return before
        for flag in ("active", "scansioni", "scansioni_file_unico"):
            if flag in changes:
                changes[flag] = 1 if changes[flag] else 0
        changes["updated_at"] = utcnow()
        sets = ", ".join(f"{k} = ?" for k in changes)
        try:
            conn.execute(f"UPDATE users SET {sets} WHERE id = ?", [*changes.values(), user_id])
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Nome utente già in uso") from None
        # Disattivazione o cambio di ruolo: le sessioni aperte decadono
        if changes.get("active") == 0 or ("role" in changes and changes["role"] != row["role"]):
            delete_user_sessions(conn, user_id)
        after = _user_out(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
        b, a = audit.diff(before, after)
        audit.log(conn, "utente_modificato", user_id=admin.id, username=admin.username,
                  entity="users", entity_id=user_id, before=b, after=a, ip=client_ip(request))
    return after


@router.post("/users/{user_id}/password")
def reset_password(user_id: int, body: PasswordReset, request: Request,
                   admin: CurrentUser = Depends(require_admin), db=Depends(get_db),
                   pw=Depends(get_passwords)):
    """Imposta una password provvisoria: l'utente dovrà cambiarla al prossimo accesso."""
    with db.read() as conn:
        row = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Utente non trovato")
    err = pw.policy_error(body.password, row["username"])
    if err:
        raise HTTPException(422, detail={"message": err, "errors": {"password": err}})
    pw_hash = pw.hash(body.password)
    with db.tx() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 1, updated_at = ? WHERE id = ?",
            (pw_hash, utcnow(), user_id),
        )
        delete_user_sessions(conn, user_id)
        audit.log(conn, "password_reimpostata", user_id=admin.id, username=admin.username,
                  entity="users", entity_id=user_id, ip=client_ip(request))
    return {"ok": True}


# ================================================================= causali

# Regola di nomenclatura: niente causali generiche
_GENERIC_CAUSALI = {"reso", "merce non scaricata / non consegnata", "merce non scaricata", "altro", "varie"}


class CausaleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=2, max_length=60)
    value_kind: Literal["none", "eur", "percent"] = "none"
    richiede_rivendita: bool = False
    sort_order: Optional[int] = Field(None, ge=0, le=100000)


class CausaleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Optional[str] = Field(None, min_length=2, max_length=60)
    value_kind: Optional[Literal["none", "eur", "percent"]] = None
    richiede_rivendita: Optional[bool] = None
    sort_order: Optional[int] = Field(None, ge=0, le=100000)
    active: Optional[bool] = None


def _check_label(label: str) -> str:
    label = re.sub(r"\s+", " ", label).strip()
    if any(ord(ch) < 32 for ch in label):
        raise HTTPException(422, detail="La causale contiene caratteri non ammessi")
    if label.lower() in _GENERIC_CAUSALI:
        raise HTTPException(422, detail="Causale troppo generica: descrivi il motivo (es. «Non ordinato»)")
    return label


@router.get("/causali")
def list_all_causali(db=Depends(get_db)):
    """Tutte le causali, anche disattivate, con il numero di righe che le usano."""
    with db.read() as conn:
        rows = conn.execute(
            "SELECT c.*, (SELECT count(*) FROM anomalie a WHERE a.causale_id = c.id AND a.deleted_at IS NULL)"
            " AS in_uso FROM causali c ORDER BY c.sort_order, c.label"
        ).fetchall()
    return {"items": [{**causale_out(r), "in_uso": r["in_uso"]} for r in rows]}


@router.post("/causali", status_code=status.HTTP_201_CREATED)
def create_causale(body: CausaleCreate, request: Request,
                   admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    label = _check_label(body.label)
    now = utcnow()
    with db.tx() as conn:
        order = body.sort_order
        if order is None:
            order = conn.execute("SELECT coalesce(max(sort_order), 0) + 10 FROM causali").fetchone()[0]
        try:
            cur = conn.execute(
                "INSERT INTO causali (label, value_kind, richiede_rivendita, sort_order, active, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 1, ?, ?)",
                (label, body.value_kind, int(body.richiede_rivendita), order, now, now),
            )
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Esiste già una causale con questo nome") from None
        out = causale_out(conn.execute("SELECT * FROM causali WHERE id = ?", (cur.lastrowid,)).fetchone())
        audit.log(conn, "causale_creata", user_id=admin.id, username=admin.username,
                  entity="causali", entity_id=out["id"], after=out, ip=client_ip(request))
    return out


@router.put("/causali/{causale_id}")
def update_causale(causale_id: int, body: CausaleUpdate, request: Request,
                   admin: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    changes = body.model_dump(exclude_none=True)
    if "label" in changes:
        changes["label"] = _check_label(changes["label"])
    with db.tx() as conn:
        row = conn.execute("SELECT * FROM causali WHERE id = ?", (causale_id,)).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Causale non trovata")
        before = causale_out(row)
        in_uso = conn.execute(
            "SELECT count(*) FROM anomalie WHERE causale_id = ? AND deleted_at IS NULL", (causale_id,)
        ).fetchone()[0]
        if "value_kind" in changes and changes["value_kind"] != row["value_kind"] and in_uso:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=(
                "La causale è già usata da righe del registro: per cambiare il tipo di valore "
                "disattivala e creane una nuova"
            ))
        if not changes:
            return before
        for k in ("richiede_rivendita", "active"):
            if k in changes:
                changes[k] = int(changes[k])
        changes["updated_at"] = utcnow()
        sets = ", ".join(f"{k} = ?" for k in changes)
        try:
            conn.execute(f"UPDATE causali SET {sets} WHERE id = ?", [*changes.values(), causale_id])
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Esiste già una causale con questo nome") from None
        after = causale_out(conn.execute("SELECT * FROM causali WHERE id = ?", (causale_id,)).fetchone())
        b, a = audit.diff(before, after)
        audit.log(conn, "causale_modificata", user_id=admin.id, username=admin.username,
                  entity="causali", entity_id=causale_id, before=b, after=a, ip=client_ip(request))
    return after


# ================================================================= audit


@router.get("/audit")
def list_audit(db=Depends(get_db),
               entity: Optional[str] = Query(None, max_length=30),
               entity_id: Optional[int] = None,
               user_id: Optional[int] = None,
               action: Optional[str] = Query(None, max_length=40),
               limit: int = Query(200, ge=1, le=1000),
               offset: int = Query(0, ge=0)):
    where, args = [], []
    for col, val in (("entity", entity), ("entity_id", entity_id), ("user_id", user_id), ("action", action)):
        if val is not None:
            where.append(f"{col} = ?")
            args.append(val)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    with db.read() as conn:
        total = conn.execute(f"SELECT count(*) FROM audit_log{clause}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM audit_log{clause} ORDER BY id DESC LIMIT ? OFFSET ?", [*args, limit, offset]
        ).fetchall()
    return {"items": [{k: r[k] for k in r.keys()} for r in rows], "total": total}
