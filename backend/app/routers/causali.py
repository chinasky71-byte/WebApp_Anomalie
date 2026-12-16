from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import current_user, get_db

router = APIRouter(prefix="/api/causali", tags=["causali"])


def causale_out(row) -> dict:
    return {
        "id": row["id"],
        "label": row["label"],
        "value_kind": row["value_kind"],
        "richiede_rivendita": bool(row["richiede_rivendita"]),
        "sort_order": row["sort_order"],
        "active": bool(row["active"]),
    }


@router.get("", dependencies=[Depends(current_user)])
def list_causali(db=Depends(get_db)):
    """Causali attive, nell'ordine della tendina."""
    with db.read() as conn:
        rows = conn.execute(
            "SELECT * FROM causali WHERE active = 1 ORDER BY sort_order, label"
        ).fetchall()
    return {"items": [causale_out(r) for r in rows]}
