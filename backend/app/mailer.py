"""Configurazione SMTP (salvata nel database cifrato) e invio delle email."""
from __future__ import annotations

import json
import re
import smtplib
import ssl
from dataclasses import asdict, dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from .db import Connection, utcnow

SETTINGS_KEY = "smtp"
_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_PLACEHOLDER = re.compile(r"\{(prog|data|righe)\}")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def render_subject(template: str, **values: Any) -> str:
    """Sostituisce solo {prog}, {data} e {righe} (niente str.format: nessun accesso ad attributi)."""
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), template)


def subject_error(template: str) -> str | None:
    rest = _PLACEHOLDER.sub("", template)
    if "{" in rest or "}" in rest:
        return "Oggetto: usa solo {prog}, {data} e {righe} tra graffe"
    return None


class MailError(RuntimeError):
    pass


@dataclass
class SmtpConfig:
    host: str = ""
    port: int = 587
    security: str = "starttls"  # starttls | ssl | none
    username: str = ""
    password: str = ""
    from_addr: str = ""
    from_name: str = "Registro Anomalie"
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    subject: str = "Registro anomalie - invio n. {prog} del {data}"
    timeout: int = 30

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("password")
        d["password_set"] = bool(self.password)
        return d

    @property
    def ready(self) -> bool:
        return bool(self.host and self.from_addr and self.to)


def load_config(conn: Connection) -> SmtpConfig:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    if row is None:
        return SmtpConfig()
    data = json.loads(row["value"])
    cfg = SmtpConfig()
    for k, v in data.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    return cfg


def save_config(conn: Connection, cfg: SmtpConfig) -> None:
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (SETTINGS_KEY, json.dumps(asdict(cfg)), utcnow()),
    )


def check_address(a: str) -> bool:
    return bool(_EMAIL.match(a)) and len(a) <= 254


def check_config(cfg: SmtpConfig) -> dict[str, str]:
    """Errori per campo (vuoto se la configurazione è valida)."""
    e: dict[str, str] = {}
    if cfg.host and not _HOST.match(cfg.host):
        e["host"] = "Nome del server non valido"
    if not 1 <= int(cfg.port) <= 65535:
        e["port"] = "Porta non valida"
    if cfg.security not in ("starttls", "ssl", "none"):
        e["security"] = "Sicurezza: starttls, ssl o none"
    if cfg.from_addr and not check_address(cfg.from_addr):
        e["from_addr"] = "Indirizzo mittente non valido"
    for k in ("to", "cc"):
        bad = [a for a in getattr(cfg, k) if not check_address(a)]
        if bad:
            e[k] = "Indirizzi non validi: " + ", ".join(bad[:3])
    if len(cfg.to) + len(cfg.cc) > 20:
        e["to"] = "Al massimo 20 destinatari"
    for k in ("username", "password", "from_name", "subject"):
        if any(ch in getattr(cfg, k) for ch in "\r\n\x00"):
            e[k] = "Contiene caratteri non ammessi"
    if not 5 <= int(cfg.timeout) <= 120:
        e["timeout"] = "Timeout tra 5 e 120 secondi"
    err = subject_error(cfg.subject)
    if err:
        e["subject"] = err
    if cfg.security == "none" and cfg.username and cfg.host.lower() not in LOCAL_HOSTS:
        e["security"] = "Con utente e password serve STARTTLS o SSL: senza, la password viaggerebbe in chiaro"
    return e


def build_message(cfg: SmtpConfig, subject: str, text: str, html: str | None = None,
                  attachments: list[tuple[str, bytes, str]] = (), to: list[str] | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg.from_name, cfg.from_addr))
    msg["To"] = ", ".join(to if to is not None else cfg.to)
    if cfg.cc and to is None:
        msg["Cc"] = ", ".join(cfg.cc)
    domain = cfg.from_addr.split("@")[-1] if "@" in cfg.from_addr else None
    msg["Message-ID"] = make_msgid(domain=domain)
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    for name, data, mime in attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


def send(cfg: SmtpConfig, msg: EmailMessage) -> list[str]:
    """Invia il messaggio e restituisce gli eventuali destinatari rifiutati (consegna parziale).

    Solleva MailError solo se il messaggio non è stato consegnato al server: un errore dopo la
    consegna (es. alla chiusura della connessione) non deve far credere che l'email non sia partita.
    """
    if not cfg.ready:
        raise MailError("Configura prima server SMTP, mittente e destinatari (Amministrazione › Email)")
    ctx = ssl.create_default_context()
    refused: dict = {}
    delivered = False
    try:
        if cfg.security == "ssl":
            server = smtplib.SMTP_SSL(cfg.host, int(cfg.port), timeout=cfg.timeout, context=ctx)
        else:
            server = smtplib.SMTP(cfg.host, int(cfg.port), timeout=cfg.timeout)
        try:
            server.ehlo()
            if cfg.security == "starttls":
                server.starttls(context=ctx)
                server.ehlo()
            if cfg.username:
                server.login(cfg.username, cfg.password)
            refused = server.send_message(msg) or {}
            delivered = True
        finally:
            try:
                server.quit()
            except Exception:  # noqa: BLE001 - la chiusura non cambia l'esito
                try:
                    server.close()
                except Exception:  # noqa: BLE001
                    pass
    except smtplib.SMTPAuthenticationError:
        raise MailError("Il server SMTP ha rifiutato nome utente o password") from None
    except smtplib.SMTPRecipientsRefused as exc:
        raise MailError("Tutti i destinatari sono stati rifiutati dal server: " + ", ".join(exc.recipients)) from None
    except smtplib.SMTPNotSupportedError:
        raise MailError("Il server non supporta STARTTLS: prova la sicurezza «ssl» o un'altra porta") from None
    except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
        if delivered:
            return list(refused)
        raise MailError(f"Invio non riuscito: {exc.__class__.__name__}: {exc}") from None
    return list(refused)
