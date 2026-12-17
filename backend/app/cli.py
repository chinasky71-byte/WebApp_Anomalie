"""Comandi di amministrazione da terminale.

    python -m app.cli gen-key                  # stampa una chiave AES-256 casuale (64 cifre esadecimali)
    python -m app.cli migrate                  # crea/aggiorna lo schema del database cifrato
    python -m app.cli create-admin USERNAME    # crea un amministratore (password chiesta a terminale)
    python -m app.cli serve                    # avvia il server su 127.0.0.1:8000 (1 worker)
    python -m app.cli backup DIR [--keep N]    # copia cifrata e verificata del database, rotazione
    python -m app.cli check [FILE]             # verifica integrità (database o una copia di backup)
"""
from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path

from .config import ConfigError, Settings
from .db import Database, IntegrityError, WrongKeyError, connect, utcnow
from .security import Passwords


def _db(settings: Settings) -> Database:
    settings.validate()
    db = Database(settings.db_path, settings.db_key)
    db.migrate()
    return db


def cmd_gen_key(_args) -> int:
    print(secrets.token_hex(32))
    return 0


def cmd_migrate(_args) -> int:
    settings = Settings.from_env()
    settings.validate()
    db = Database(settings.db_path, settings.db_key)
    applied = db.migrate()
    db.close()
    print("Migrazioni applicate: " + (", ".join(applied) if applied else "nessuna (schema aggiornato)"))
    return 0


def cmd_create_admin(args) -> int:
    settings = Settings.from_env()
    pw = Passwords(settings)
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Ripeti la password: "):
        print("Le password non coincidono", file=sys.stderr)
        return 1
    err = pw.policy_error(password, args.username)
    if err:
        print(err, file=sys.stderr)
        return 1
    db = _db(settings)
    now = utcnow()
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, display_name, active,"
                " must_change_password, created_at, updated_at) VALUES (?, ?, 'admin', ?, 1, 0, ?, ?)",
                (args.username, pw.hash(password), args.display_name or args.username, now, now),
            )
            conn.execute(
                "INSERT INTO audit_log (at, username, action, entity) VALUES (?, ?, 'admin_creato_da_cli', 'users')",
                (now, args.username),
            )
    except IntegrityError:
        print("Nome utente già in uso", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"Amministratore «{args.username}» creato")
    return 0


def _check_file(path: str, key: str) -> str:
    conn = connect(path, key)
    try:
        res = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.execute("SELECT count(*) FROM anomalie").fetchone()
        return res
    finally:
        conn.close()


def cmd_backup(args) -> int:
    """Copia a caldo con l'API di backup di SQLite: la copia resta cifrata con la stessa chiave."""
    settings = Settings.from_env()
    settings.validate()
    if not Path(settings.db_path).is_file():
        print(f"Database non trovato: {settings.db_path}", file=sys.stderr)
        return 1
    dest_dir = Path(args.dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_dir, 0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = dest_dir / f"registro-{stamp}.db"
    n = 1
    while final.exists():
        final = dest_dir / f"registro-{stamp}-{n}.db"
        n += 1
    tmp = dest_dir / f".registro-{stamp}.db.tmp"
    src = connect(settings.db_path, settings.db_key)
    try:
        dst = connect(str(tmp), settings.db_key)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    for extra in (Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        extra.unlink(missing_ok=True)
    res = _check_file(str(tmp), settings.db_key)
    if res != "ok":
        tmp.unlink(missing_ok=True)
        print(f"Backup NON valido (integrity_check: {res})", file=sys.stderr)
        return 1
    os.chmod(tmp, 0o600)
    tmp.rename(final)
    olds = sorted(dest_dir.glob("registro-*.db"), key=lambda p: p.stat().st_mtime)
    for old in olds[: max(0, len(olds) - args.keep)]:
        old.unlink()
    print(f"Backup creato e verificato: {final}")
    return 0


def cmd_check(args) -> int:
    settings = Settings.from_env()
    settings.validate()
    path = args.file or settings.db_path
    if not Path(path).is_file():
        print(f"File non trovato: {path} (usa un percorso assoluto)", file=sys.stderr)
        return 1
    try:
        res = _check_file(path, settings.db_key)
    except WrongKeyError as exc:
        print(f"{path}: {exc}", file=sys.stderr)
        return 1
    print(f"{path}: {res}")
    return 0 if res == "ok" else 1


# Unico proxy fidato: Caddy sulla stessa macchina. Caddy riscrive X-Forwarded-For con l'IP reale
# del client (in modalità Cloudflare Tunnel lo prende da Cf-Connecting-Ip), vedi deploy/caddy/.
TRUSTED_PROXIES = "127.0.0.1"


def cmd_serve(args) -> int:
    import uvicorn

    # Memoria e /proc/<pid>/environ del server non leggibili da altri processi dello stesso
    # utente (es. il processo che comprime le scansioni): la chiave del database resta qui.
    try:
        import ctypes

        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
    except (OSError, AttributeError):
        pass

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips=TRUSTED_PROXIES,
        server_header=False,
        log_level="info",
        # 3 operatori + 1 amministratore: un tetto basso protegge la RAM del Raspberry Pi
        limit_concurrency=args.limit_concurrency,
        timeout_keep_alive=10,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Registro Anomalie")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen-key", help="genera una chiave per il database").set_defaults(func=cmd_gen_key)
    sub.add_parser("migrate", help="crea o aggiorna lo schema").set_defaults(func=cmd_migrate)
    a = sub.add_parser("create-admin", help="crea un amministratore")
    a.add_argument("username")
    a.add_argument("--display-name", default=None)
    a.set_defaults(func=cmd_create_admin)
    s = sub.add_parser("serve", help="avvia il server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--limit-concurrency", type=int, default=40)
    s.set_defaults(func=cmd_serve)
    b = sub.add_parser("backup", help="copia cifrata e verificata del database")
    b.add_argument("dir")
    b.add_argument("--keep", type=int, default=30, help="copie da conservare (default 30)")
    b.set_defaults(func=cmd_backup)
    c = sub.add_parser("check", help="verifica l'integrità del database o di un backup")
    c.add_argument("file", nargs="?")
    c.set_defaults(func=cmd_check)
    args = p.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"Errore di configurazione: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
