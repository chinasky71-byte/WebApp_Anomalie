"""Configurazione letta dalle variabili d'ambiente (prefisso REGISTRO_).

Nessun segreto nel codice: la chiave del database arriva da un file leggibile
solo dall'utente di servizio (REGISTRO_DB_KEY_FILE) o, in alternativa, da una
variabile d'ambiente impostata da systemd (REGISTRO_DB_KEY).
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "si", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw and raw.strip() else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw and raw.strip() else default


def read_key_file(path: str | Path, *, check_permissions: bool = True) -> str:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"File chiave non trovato: {p}")
    if check_permissions and os.name == "posix":
        mode = stat.S_IMODE(p.stat().st_mode)
        if mode & 0o077:
            raise ConfigError(
                f"Il file chiave {p} è leggibile da altri utenti (permessi {oct(mode)}): "
                "usare chmod 400"
            )
    key = p.read_text(encoding="utf-8").strip()
    if not key:
        raise ConfigError(f"Il file chiave {p} è vuoto")
    return key


@dataclass
class Settings:
    db_path: str = "data/registro.db"
    db_key: str = field(default="", repr=False)

    # Sessione e cookie
    cookie_secure: bool = True
    session_idle_minutes: int = 30
    session_absolute_hours: int = 8
    allowed_origins: tuple[str, ...] = ()

    # Login: 5 tentativi falliti in 15 minuti per utente e per IP, poi attesa crescente
    login_max_failures: int = 5
    login_window_minutes: int = 15
    login_fail_delay_seconds: float = 0.5

    # Argon2id (default argon2-cffi = profilo RFC 9106 a bassa memoria: t=3, m=64 MiB, p=4)
    argon2_time_cost: int = 3
    argon2_memory_kib: int = 65536
    argon2_parallelism: int = 4

    password_min_length: int = 12

    @property
    def session_cookie_name(self) -> str:
        # Il prefisso __Host- è accettato dai browser solo con Secure, Path=/ e senza Domain.
        return "__Host-registro_session" if self.cookie_secure else "registro_session"

    @classmethod
    def from_env(cls) -> "Settings":
        key = os.environ.get("REGISTRO_DB_KEY", "")
        key_file = os.environ.get("REGISTRO_DB_KEY_FILE", "")
        if key_file:
            key = read_key_file(
                key_file,
                check_permissions=_env_bool("REGISTRO_DB_KEY_FILE_CHECK_PERMS", True),
            )
        origins = tuple(
            o.strip().rstrip("/")
            for o in os.environ.get("REGISTRO_ALLOWED_ORIGINS", "").split(",")
            if o.strip()
        )
        return cls(
            db_path=os.environ.get("REGISTRO_DB_PATH", cls.db_path),
            db_key=key,
            cookie_secure=_env_bool("REGISTRO_COOKIE_SECURE", True),
            session_idle_minutes=_env_int("REGISTRO_SESSION_IDLE_MINUTES", 30),
            session_absolute_hours=_env_int("REGISTRO_SESSION_ABSOLUTE_HOURS", 8),
            allowed_origins=origins,
            login_max_failures=_env_int("REGISTRO_LOGIN_MAX_FAILURES", 5),
            login_window_minutes=_env_int("REGISTRO_LOGIN_WINDOW_MINUTES", 15),
            login_fail_delay_seconds=_env_float("REGISTRO_LOGIN_FAIL_DELAY", 0.5),
            argon2_time_cost=_env_int("REGISTRO_ARGON2_TIME_COST", 3),
            argon2_memory_kib=_env_int("REGISTRO_ARGON2_MEMORY_KIB", 65536),
            argon2_parallelism=_env_int("REGISTRO_ARGON2_PARALLELISM", 4),
            password_min_length=_env_int("REGISTRO_PASSWORD_MIN_LENGTH", 12),
        )

    def validate(self) -> None:
        if not self.db_key:
            raise ConfigError(
                "Chiave del database mancante: impostare REGISTRO_DB_KEY_FILE (consigliato) "
                "o REGISTRO_DB_KEY"
            )
        if len(self.db_key) < 16:
            raise ConfigError("La chiave del database deve avere almeno 16 caratteri")
