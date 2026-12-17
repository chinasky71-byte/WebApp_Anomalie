from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

from .. import audit
from ..db import utcnow
from ..deps import CurrentUser, client_ip, get_db, get_passwords, get_settings, session_user
from ..security import (
    create_session,
    delete_session,
    delete_user_sessions,
    hash_token,
    login_block_seconds,
    record_login_attempt,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Riga nel journal per ogni accesso fallito o bloccato: la legge fail2ban (deploy/fail2ban).
# L'IP è il primo e unico dato variabile della riga, così il nome utente non può falsarlo.
seclog = logging.getLogger("registro.sicurezza")


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=256)


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def _user_out(row, csrf: str) -> dict:
    return {
        "user": {
            "id": row["id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "role": row["role"],
            "must_change_password": bool(row["must_change_password"]),
            # caricamento delle scansioni nelle righe (Allegato PTF / allegati rivendita)
            "scansioni": bool(row["scansioni"]) if "scansioni" in row.keys() else True,
            "scansioni_file_unico": bool(row["scansioni_file_unico"]) if "scansioni_file_unico" in row.keys() else False,
        },
        "csrf_token": csrf,
    }


def _set_cookie(response: Response, settings, token: str) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_absolute_hours * 3600,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response,
          settings=Depends(get_settings), db=Depends(get_db), pw=Depends(get_passwords)):
    username = body.username.strip()
    ip = client_ip(request)

    with db.tx() as conn:
        wait = login_block_seconds(conn, settings, username, ip)
        if wait > 0:
            audit.log(conn, "login_bloccato", username=username[:60], ip=ip)
    if wait > 0:
        seclog.warning("login bloccato ip=%s", ip)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Troppi tentativi falliti: riprova tra {max(1, round(wait / 60))} minuti",
            headers={"Retry-After": str(wait)},
        )

    with db.read() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, role, active, must_change_password, password_hash,"
            " scansioni, scansioni_file_unico"
            " FROM users WHERE username = ?",
            (username,),
        ).fetchone()

    # La verifica Argon2 avviene fuori dal lock del database (è lenta per scelta)
    ok = pw.verify(row["password_hash"] if row else None, body.password)
    ok = ok and bool(row["active"])

    if not ok:
        with db.tx() as conn:
            record_login_attempt(conn, username, ip, success=False)
            audit.log(conn, "login_fallito", username=username[:60], ip=ip)
        seclog.warning("login fallito ip=%s", ip)
        if settings.login_fail_delay_seconds:
            time.sleep(settings.login_fail_delay_seconds)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Nome utente o password non corretti")

    new_hash = pw.hash(body.password) if pw.needs_rehash(row["password_hash"]) else None
    with db.tx() as conn:
        record_login_attempt(conn, username, ip, success=True)
        # Un nuovo id di sessione a ogni login; una sessione precedente sullo stesso browser decade
        old = request.cookies.get(settings.session_cookie_name)
        if old:
            delete_session(conn, hash_token(old))
        token, csrf = create_session(conn, settings, row["id"], ip, request.headers.get("user-agent"))
        now = utcnow()
        if new_hash:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, row["id"]))
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
        audit.log(conn, "login", user_id=row["id"], username=row["username"], ip=ip)
    _set_cookie(response, settings, token)
    return _user_out(row, csrf)


@router.post("/logout")
def logout(request: Request, response: Response, user: CurrentUser = Depends(session_user),
           settings=Depends(get_settings), db=Depends(get_db)):
    with db.tx() as conn:
        delete_session(conn, user.session.id_hash)
        audit.log(conn, "logout", user_id=user.id, username=user.username, ip=client_ip(request))
    response.delete_cookie(settings.session_cookie_name, path="/", secure=settings.cookie_secure,
                           httponly=True, samesite="strict")
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser = Depends(session_user), db=Depends(get_db)):
    with db.read() as conn:
        row = conn.execute(
            "SELECT id, username, display_name, role, must_change_password, scansioni, scansioni_file_unico"
            " FROM users WHERE id = ?",
            (user.id,),
        ).fetchone()
    return _user_out(row, user.session.csrf_token)


@router.post("/password")
def change_password(body: PasswordIn, request: Request, user: CurrentUser = Depends(session_user),
                    db=Depends(get_db), pw=Depends(get_passwords)):
    with db.read() as conn:
        current_hash = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user.id,)).fetchone()[0]
    if not pw.verify(current_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="La password attuale non è corretta")
    err = pw.policy_error(body.new_password, user.username)
    if err is None and body.new_password == body.current_password:
        err = "La nuova password deve essere diversa da quella attuale"
    if err:
        raise HTTPException(422,
                            detail={"message": err, "errors": {"new_password": err}})
    new_hash = pw.hash(body.new_password)
    with db.tx() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
            (new_hash, utcnow(), user.id),
        )
        # Le altre sessioni dell'utente vengono chiuse
        delete_user_sessions(conn, user.id, except_id_hash=user.session.id_hash)
        audit.log(conn, "password_cambiata", user_id=user.id, username=user.username,
                  entity="users", entity_id=user.id, ip=client_ip(request))
    return {"ok": True}
