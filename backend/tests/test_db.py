"""Database cifrato: il file non si legge senza la chiave giusta."""
from __future__ import annotations

import sqlite3

import pytest

from app.config import ConfigError, Settings, read_key_file
from app.db import Database, WrongKeyError


def test_file_cifrato_non_leggibile_senza_chiave(app, client, users, settings):
    with app.state.db.tx() as conn:
        conn.execute("UPDATE users SET display_name = 'NOME-SEGRETO-XYZ' WHERE username = 'op1'")
    with app.state.db.read() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw = open(settings.db_path, "rb").read()
    assert not raw.startswith(b"SQLite format 3")
    assert b"NOME-SEGRETO-XYZ" not in raw
    assert b"CREATE TABLE" not in raw

    plain = sqlite3.connect(settings.db_path)
    with pytest.raises(sqlite3.DatabaseError):
        plain.execute("SELECT * FROM sqlite_master").fetchall()
    plain.close()


def test_chiave_errata_rifiutata(app, client, settings):
    with pytest.raises(WrongKeyError):
        Database(settings.db_path, "a" * 64)
    with pytest.raises(WrongKeyError):
        Database(settings.db_path, "passphrase-sbagliata-123")


def test_passphrase_con_apici(tmp_path):
    db = Database(str(tmp_path / "x.db"), "chiave con l'apice e \"virgolette\"")
    db.migrate()
    db.close()
    db2 = Database(str(tmp_path / "x.db"), "chiave con l'apice e \"virgolette\"")
    with db2.read() as conn:
        assert conn.execute("SELECT count(*) FROM causali").fetchone()[0] == 11
    db2.close()


def test_migrazioni_idempotenti(app, client):
    assert app.state.db.migrate() == []


def test_causali_iniziali(app, client):
    with app.state.db.read() as conn:
        rows = {r["label"]: (r["value_kind"], r["richiede_rivendita"]) for r in conn.execute("SELECT * FROM causali")}
    assert len(rows) == 11
    assert rows["Prezzo €"] == ("eur", 0)
    assert rows["Sconto %"] == ("percent", 0)
    assert rows["Richiesta rivendita ad altro cliente"] == ("none", 1)
    assert "Reso" not in rows


def test_audit_log_append_only(app, client):
    from app.db import IntegrityError

    with app.state.db.tx() as conn:
        conn.execute("INSERT INTO audit_log (at, action) VALUES ('2026-01-01T00:00:00Z', 'prova')")
    for sql in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(IntegrityError):
            with app.state.db.tx() as conn:
                conn.execute(sql)


def test_vincoli_check_nel_database(app, client, users):
    """Anche scrivendo direttamente nel DB, cf con decimali e U.M. errate sono rifiutati."""
    from app.db import IntegrityError

    base = (
        "INSERT INTO anomalie (created_by, created_at, updated_by, updated_at, o_codice_cliente,"
        " o_denominazione, o_documento, o_data, causale_id, prodotto, o_um, o_qta_milli)"
        " VALUES (?, 'x', ?, 'x', '1', 'A', '1', '2026-01-01', 1, 'P', ?, ?)"
    )
    uid = users["op1"]
    for um, qta in (("cf", 2500), ("lt", 1000), ("kg", 0)):
        with pytest.raises(IntegrityError):
            with app.state.db.tx() as conn:
                conn.execute(base, (uid, uid, um, qta))
    with pytest.raises(IntegrityError):
        with app.state.db.tx() as conn:
            conn.execute(base.replace("'2026-01-01'", "'2026-02-30'"), (uid, uid, "kg", 1000))
    with app.state.db.tx() as conn:
        conn.execute(base, (uid, uid, "kg", 1000))
    with pytest.raises(IntegrityError):
        with app.state.db.tx() as conn:
            conn.execute("DELETE FROM anomalie")


def test_chiave_obbligatoria():
    with pytest.raises(ConfigError):
        Settings(db_key="").validate()


def test_file_chiave_con_permessi_larghi(tmp_path):
    p = tmp_path / "key"
    p.write_text("a" * 64)
    p.chmod(0o644)
    with pytest.raises(ConfigError):
        read_key_file(p)
    p.chmod(0o400)
    assert read_key_file(p) == "a" * 64


def test_backup_cifrato_e_verificato(tmp_path, monkeypatch):
    """`app.cli backup` crea una copia cifrata, verificata, con rotazione."""
    import secrets as _s
    from app import cli
    from app.db import Database

    key = _s.token_hex(32)
    db_path = tmp_path / "registro.db"
    d = Database(str(db_path), key)
    d.migrate()
    d.close()
    monkeypatch.setenv("REGISTRO_DB_PATH", str(db_path))
    monkeypatch.setenv("REGISTRO_DB_KEY", key)
    monkeypatch.delenv("REGISTRO_DB_KEY_FILE", raising=False)
    out = tmp_path / "bk"
    for _ in range(3):
        assert cli.main(["backup", str(out), "--keep", "2"]) == 0
    files = sorted(out.glob("registro-*.db"))
    assert len(files) == 2
    assert not files[0].read_bytes().startswith(b"SQLite format 3")
    assert cli.main(["check", str(files[-1])]) == 0
    monkeypatch.setenv("REGISTRO_DB_KEY", _s.token_hex(32))
    assert cli.main(["check", str(files[-1])]) == 1
