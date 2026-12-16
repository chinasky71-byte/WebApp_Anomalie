"""Audit log append-only (protetto da trigger nel database)."""
from __future__ import annotations

import json
from typing import Any

from .db import Connection, utcnow

_SECRET_KEYS = {"password", "password_hash", "csrf_token", "smtp_password"}


def _clean(data: dict[str, Any] | None) -> str | None:
    if data is None:
        return None
    safe = {k: v for k, v in data.items() if k not in _SECRET_KEYS}
    return json.dumps(safe, ensure_ascii=False, sort_keys=True, default=str)


def diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Solo i campi cambiati, per tenere il log compatto."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after.get(k) for k in keys}


def log(
    conn: Connection,
    action: str,
    *,
    user_id: int | None = None,
    username: str | None = None,
    entity: str | None = None,
    entity_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO audit_log (at, user_id, username, action, entity, entity_id, before, after, ip)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (utcnow(), user_id, username, action, entity, entity_id, _clean(before), _clean(after), ip),
    )
