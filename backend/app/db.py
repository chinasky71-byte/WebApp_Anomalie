"""Accesso al database SQLite cifrato con SQLCipher 4 (AES-256).

Una sola connessione condivisa, protetta da un lock: con un solo worker Uvicorn e
al massimo 4 utenti la serializzazione non pesa, e si evita di ripetere a ogni
richiesta la derivazione della chiave (PBKDF2-SHA512, 256.000 iterazioni), che su
un Raspberry Pi costa centinaia di millisecondi.
"""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Any, Iterator

from sqlcipher3 import dbapi2 as sqlcipher

DatabaseError = sqlcipher.DatabaseError
IntegrityError = sqlcipher.IntegrityError
Connection = sqlcipher.Connection

_HEX_KEY = re.compile(r"^[0-9a-fA-F]{64}$")


class WrongKeyError(RuntimeError):
    pass


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key_pragma(key: str) -> str:
    """PRAGMA key senza concatenare testo non controllato.

    64 cifre esadecimali = chiave grezza a 256 bit (nessuna derivazione);
    altrimenti passphrase, con gli apici raddoppiati.
    """
    if _HEX_KEY.match(key):
        return f"PRAGMA key = \"x'{key.lower()}'\""
    return "PRAGMA key = '" + key.replace("'", "''") + "'"


def connect(path: str, key: str) -> Connection:
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlcipher.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlcipher.Row
    conn.execute(_key_pragma(key))
    try:
        # Prima lettura: fallisce se la chiave è errata o il file non è cifrato con SQLCipher
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except DatabaseError as exc:
        conn.close()
        raise WrongKeyError("Impossibile aprire il database: chiave errata o file non valido") from exc
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def _migration_files() -> list[tuple[int, str, str]]:
    out = []
    for entry in resources.files("app.migrations").iterdir():
        m = re.match(r"^(\d{4})_.+\.sql$", entry.name)
        if m:
            out.append((int(m.group(1)), entry.name, entry.read_text(encoding="utf-8")))
    return sorted(out)


def migrate(conn: Connection) -> list[str]:
    """Applica in ordine le migrazioni non ancora eseguite. Ognuna è atomica."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for version, name, sql in _migration_files():
        if version in done:
            continue
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _split_sql(sql):
                conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, utcnow()),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        applied.append(name)
    return applied


def _split_sql(sql: str) -> list[str]:
    """Divide uno script in istruzioni complete (gestisce i trigger BEGIN...END)."""
    statements, buf = [], ""
    for line in sql.splitlines(keepends=True):
        if line.strip().startswith("--") and not buf.strip():
            continue
        buf += line
        if sqlcipher.complete_statement(buf):
            if buf.strip():
                statements.append(buf.strip())
            buf = ""
    if buf.strip():
        statements.append(buf.strip())
    return statements


class Database:
    def __init__(self, path: str, key: str):
        self.path = path
        self._conn = connect(path, key)
        self._lock = threading.RLock()

    def migrate(self) -> list[str]:
        with self._lock:
            return migrate(self._conn)

    @contextmanager
    def read(self) -> Iterator[Connection]:
        with self._lock:
            yield self._conn

    @contextmanager
    def tx(self) -> Iterator[Connection]:
        """Transazione in scrittura: COMMIT se il blocco termina, ROLLBACK su eccezione."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except DatabaseError:
                pass
            self._conn.close()


def row_to_dict(row: Any) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()} if row is not None else {}
