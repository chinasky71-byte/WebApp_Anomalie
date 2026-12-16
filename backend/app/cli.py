"""Comandi di amministrazione da terminale.

    python -m app.cli gen-key                  # stampa una chiave AES-256 casuale (64 cifre esadecimali)
    python -m app.cli migrate                  # crea/aggiorna lo schema del database cifrato
    python -m app.cli create-admin USERNAME    # crea un amministratore (password chiesta a terminale)
    python -m app.cli serve                    # avvia il server su 127.0.0.1:8000 (1 worker)
"""
from __future__ import annotations

import argparse
import getpass
import secrets
import sys

from .config import ConfigError, Settings
from .db import Database, IntegrityError, utcnow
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


def cmd_serve(args) -> int:
    import uvicorn

    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        workers=1,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        server_header=False,
        log_level="info",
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
    s.set_defaults(func=cmd_serve)
    args = p.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"Errore di configurazione: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
