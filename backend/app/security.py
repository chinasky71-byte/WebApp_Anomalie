"""Password (Argon2id), sessioni lato server, token CSRF e limite ai tentativi di login."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .config import Settings
from .db import Connection

ISO = "%Y-%m-%dT%H:%M:%SZ"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt: datetime) -> str:
    return dt.strftime(ISO)


def _parse(s: str) -> datetime:
    return datetime.strptime(s, ISO).replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- password


class Passwords:
    """Argon2id. Al massimo 2 calcoli alla volta: ognuno usa ~64 MiB di RAM, e su un Raspberry Pi
    molti login in parallelo esaurirebbero la memoria del servizio."""

    _slots = threading.BoundedSemaphore(2)

    def __init__(self, settings: Settings):
        self._ph = PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_kib,
            parallelism=settings.argon2_parallelism,
            type=Type.ID,
        )
        self.min_length = settings.password_min_length
        # Hash fittizio per uniformare i tempi quando l'utente non esiste
        self._dummy = self._ph.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        with self._slots:
            return self._ph.hash(password)

    def verify(self, stored_hash: str | None, password: str) -> bool:
        try:
            with self._slots:
                return self._ph.verify(stored_hash or self._dummy, password) and stored_hash is not None
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, stored_hash: str) -> bool:
        return self._ph.check_needs_rehash(stored_hash)

    def policy_error(self, password: str, username: str | None = None) -> str | None:
        if len(password) < self.min_length:
            return f"La password deve avere almeno {self.min_length} caratteri"
        if len(password) > 128:
            return "La password può avere al massimo 128 caratteri"
        if username and username.lower() in password.lower():
            return "La password non può contenere il nome utente"
        if len(set(password)) < 5:
            return "La password è troppo ripetitiva"
        return None


# ---------------------------------------------------------------- sessioni


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def csrf_matches(expected: str, received: str | None) -> bool:
    return bool(received) and hmac.compare_digest(expected.encode(), received.encode())


@dataclass
class SessionInfo:
    id_hash: str
    user_id: int
    csrf_token: str


def create_session(
    conn: Connection, settings: Settings, user_id: int, ip: str | None, user_agent: str | None
) -> tuple[str, str]:
    """Crea una sessione e restituisce (token del cookie, token CSRF)."""
    token = secrets.token_urlsafe(32)  # 256 bit
    csrf = secrets.token_urlsafe(32)
    now = _now()
    expires = now + timedelta(hours=settings.session_absolute_hours)
    conn.execute(
        "INSERT INTO sessions (id_hash, user_id, csrf_token, created_at, last_seen, expires_at, ip, user_agent)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (hash_token(token), user_id, csrf, _iso(now), _iso(now), _iso(expires), ip, (user_agent or "")[:200]),
    )
    # pulizia delle sessioni scadute
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_iso(now),))
    return token, csrf


def load_session(conn: Connection, settings: Settings, token: str | None) -> SessionInfo | None:
    """Sessione valida (non scaduta, non inattiva) oppure None. Aggiorna last_seen."""
    if not token or len(token) > 200:
        return None
    id_hash = hash_token(token)
    row = conn.execute(
        "SELECT id_hash, user_id, csrf_token, last_seen, expires_at FROM sessions WHERE id_hash = ?",
        (id_hash,),
    ).fetchone()
    if row is None:
        return None
    now = _now()
    idle_limit = _parse(row["last_seen"]) + timedelta(minutes=settings.session_idle_minutes)
    if now >= _parse(row["expires_at"]) or now >= idle_limit:
        conn.execute("DELETE FROM sessions WHERE id_hash = ?", (id_hash,))
        return None
    # Riduce le scritture: last_seen si aggiorna al massimo una volta ogni 30 secondi
    if (now - _parse(row["last_seen"])).total_seconds() >= 30:
        conn.execute("UPDATE sessions SET last_seen = ? WHERE id_hash = ?", (_iso(now), id_hash))
    return SessionInfo(row["id_hash"], row["user_id"], row["csrf_token"])


def delete_session(conn: Connection, id_hash: str) -> None:
    conn.execute("DELETE FROM sessions WHERE id_hash = ?", (id_hash,))


def delete_user_sessions(conn: Connection, user_id: int, except_id_hash: str | None = None) -> None:
    if except_id_hash:
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND id_hash <> ?", (user_id, except_id_hash))
    else:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


# ---------------------------------------------------------------- limite login


def login_block_seconds(conn: Connection, settings: Settings, username: str, ip: str) -> int:
    """Secondi di attesa prima di un nuovo tentativo (0 = consentito).

    Si contano i fallimenti degli ultimi `login_window_minutes` minuti, separatamente
    per utente e per IP, a partire dall'ultimo accesso riuscito di quell'utente.
    Oltre la soglia l'attesa raddoppia a ogni fallimento: 1, 2, 4... minuti, fino a 15.
    """
    now = _now()
    since = _iso(now - timedelta(minutes=settings.login_window_minutes))
    worst = 0
    for col, value in (("username", username), ("ip", ip)):
        last_ok = None
        if col == "username":
            r = conn.execute(
                "SELECT max(at) FROM login_attempts WHERE username = ? AND success = 1", (value,)
            ).fetchone()
            last_ok = r[0]
        start = max(since, last_ok) if last_ok else since
        row = conn.execute(
            f"SELECT count(*), max(at) FROM login_attempts WHERE {col} = ? AND success = 0 AND at > ?",
            (value, start),
        ).fetchone()
        failures, last_fail = row[0], row[1]
        if failures >= settings.login_max_failures and last_fail:
            extra = failures - settings.login_max_failures
            wait = min(60 * (2 ** min(extra, 10)), settings.login_window_minutes * 60)
            remaining = int((_parse(last_fail) + timedelta(seconds=wait) - now).total_seconds())
            worst = max(worst, remaining)
    return max(worst, 0)


def record_login_attempt(conn: Connection, username: str, ip: str, success: bool) -> None:
    now = _now()
    conn.execute(
        "INSERT INTO login_attempts (username, ip, at, success) VALUES (?, ?, ?, ?)",
        (username[:60], ip, _iso(now), 1 if success else 0),
    )
    # i tentativi più vecchi di 30 giorni non servono più
    conn.execute("DELETE FROM login_attempts WHERE at < ?", (_iso(now - timedelta(days=30)),))
