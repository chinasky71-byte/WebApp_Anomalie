"""Regole di validazione di una riga del registro (lato server, autorevoli).

Sono le stesse regole del mockup della pagina di inserimento, con gli stessi messaggi,
così l'interfaccia può mostrare l'errore accanto alla cella:

* obbligatori: Codice Cliente, Denominazione, Documento, Data, Causale, Descrizione
  Prodotto, U.M., Q.ta (+ valore della causale se la causale lo richiede);
* U.M. cf → solo interi positivi; U.M. kg → maggiore di 0, massimo 3 decimali;
* Prezzo € → importo > 0, massimo 2 decimali; Sconto % → 0 < valore ≤ 100;
* con una causale che richiede la rivendita («Richiesta rivendita ad altro cliente»),
  oppure se la rivendita è compilata anche solo in parte, sono obbligatori nella rivendita
  Codice Cliente, Denominazione, U.M., Quantità e Prezzo;
* il Prezzo della rivendita accetta anche il testo «listino» (maiuscole o minuscole):
  la riga si salva, ma non si può validare né inviare finché il validatore non scrive
  un prezzo numerico (vedi LISTINO_BLOCCO).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

REQ = "Campo obbligatorio"
RIVREQ = "Rivendita compilata: obbligatori Codice, Denominazione, U.M., Quantità e Prezzo"
RIV2REQ = "Obbligatorio con la causale «Richiesta rivendita ad altro cliente»"
LISTINO = "listino"
LISTINO_BLOCCO = "prezzo rivendita «listino»: scrivi il prezzo in euro al posto di «listino», salva e poi valida"

# Campi esposti dall'API (nomi uguali a quelli del mockup) → colonne del database
TEXT_FIELDS = {
    # campo API: (colonna, lunghezza massima, solo cifre)
    "o_cod": ("o_codice_cliente", 10, True),
    "o_den": ("o_denominazione", 80, False),
    "o_doc": ("o_documento", 12, True),
    "o_prod": ("prodotto", 60, False),
    "r_cod": ("r_codice_cliente", 10, True),
    "r_den": ("r_denominazione", 80, False),
    "r_doc": ("r_documento", 30, False),
    "note": ("altre_note", 200, False),
    "ddt_n": ("ddt_rivendita_n", 30, False),
}
RIV_FIELDS = ("r_cod", "r_den", "r_doc", "r_data", "r_um", "r_qta", "r_prezzo", "r_sconto")
RIV_REQUIRED = ("r_cod", "r_den", "r_um", "r_qta", "r_prezzo")
ORIG_REQUIRED = ("o_cod", "o_den", "o_doc", "o_data", "causale_id", "o_prod", "o_um", "o_qta")

LABELS = {
    "o_cod": "Codice Cliente (K)",
    "o_den": "Denominazione Cliente (L)",
    "o_doc": "Documento (M)",
    "o_data": "Data (N)",
    "causale_id": "Causale (O)",
    "causale_value": "Valore causale",
    "o_prod": "Descrizione Prodotto (P)",
    "o_um": "U.M. (Q)",
    "o_qta": "Q.ta (Q)",
    "r_cod": "Rivendita · Codice Cliente (T)",
    "r_den": "Rivendita · Denominazione (U)",
    "r_doc": "Rivendita · Documento (V)",
    "r_data": "Rivendita · Data (W)",
    "r_um": "Rivendita · U.M. (X)",
    "r_qta": "Rivendita · Quantità (X)",
    "r_prezzo": "Rivendita · Prezzo (Y)",
    "r_sconto": "Rivendita · Sconto % (Z)",
    "note": "Altre note (AC)",
    "ddt_n": "N° DDT rivendita (AD)",
    "ddt_firm": "Copia DDT rivendita firmato (AE)",
}

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_DIGITS = re.compile(r"^\d+$", re.ASCII)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)
_CF = re.compile(r"^[1-9]\d{0,8}$", re.ASCII)
_KG = re.compile(r"^\d{1,9}([.,]\d{1,3})?$", re.ASCII)
_DEC2 = re.compile(r"^\d{1,9}([.,]\d{1,2})?$", re.ASCII)


@dataclass(frozen=True)
class Causale:
    id: int
    label: str
    value_kind: str  # none | eur | percent
    richiede_rivendita: bool
    active: bool


def _text(v: Any) -> str:
    if v is None:
        return ""
    s = unicodedata.normalize("NFC", str(v))
    return s.strip()


def is_listino(v: Any) -> bool:
    """Prezzo della rivendita scritto come «listino» (spazi e maiuscole non contano)."""
    return _text(v).casefold() == LISTINO


def _dec(s: str) -> Decimal:
    return Decimal(s.replace(",", "."))


def _qta_milli(um: str, raw: str, field: str, errors: dict[str, str]) -> int | None:
    if not raw or not um or field in errors:
        return None
    if um == "cf":
        if not _CF.match(raw):
            errors[field] = "Con cf solo numeri interi positivi (es. 4)"
            return None
        return int(raw) * 1000
    if not _KG.match(raw) or not _dec(raw) > 0:
        errors[field] = "Con kg un numero maggiore di 0, al massimo 3 decimali (es. 11,222)"
        return None
    return int(_dec(raw) * 1000)


def _date(raw: str, field: str, errors: dict[str, str]) -> str | None:
    if not raw:
        return None
    try:
        if not _DATE.match(raw):
            raise ValueError
        d = date.fromisoformat(raw)
    except ValueError:
        errors[field] = "Data non valida (formato AAAA-MM-GG)"
        return None
    if not 2000 <= d.year <= 2100:
        errors[field] = "Data fuori dall'intervallo ammesso"
        return None
    return d.isoformat()


def _eur_cent(raw: str, field: str, errors: dict[str, str], msg_zero: str) -> int | None:
    if not raw:
        return None
    if not _DEC2.match(raw):
        errors[field] = "Solo numeri, al massimo 2 decimali"
        return None
    v = _dec(raw)
    if not v > 0:
        errors[field] = msg_zero
        return None
    return int(v * 100)


def _pct_bp(raw: str, field: str, errors: dict[str, str]) -> int | None:
    if not raw:
        return None
    if not _DEC2.match(raw):
        errors[field] = "Solo numeri, al massimo 2 decimali"
        return None
    v = _dec(raw)
    if not (0 < v <= 100):
        errors[field] = "Lo sconto deve essere tra 0 e 100"
        return None
    return int(v * 100)


def validate_anomalia(
    data: dict[str, Any], causale: Causale | None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Valida e normalizza una riga completa.

    Restituisce (colonne per il database, errori per campo). Se gli errori non sono
    vuoti la riga non va salvata: nessuna riga parziale entra nel registro.
    """
    errors: dict[str, str] = {}
    clean: dict[str, Any] = {}
    raw = {k: _text(data.get(k)) for k in LABELS}
    raw["causale_id"] = data.get("causale_id")

    # Testi: caratteri di controllo, lunghezza, solo cifre dove richiesto
    for field, (col, max_len, digits_only) in TEXT_FIELDS.items():
        v = raw[field]
        if v and _CONTROL.search(v):
            errors[field] = "Contiene caratteri non ammessi"
        elif len(v) > max_len:
            errors[field] = f"Al massimo {max_len} caratteri"
        elif v and digits_only and not _DIGITS.match(v):
            errors[field] = "Questo campo accetta solo cifre"
        clean[col] = v or None

    # Obbligatori del blocco principale
    for field in ORIG_REQUIRED:
        if field == "causale_id":
            if raw["causale_id"] in (None, ""):
                errors[field] = REQ
        elif not raw[field]:
            errors.setdefault(field, REQ)

    # Causale e valore dinamico
    kind = "none"
    if raw["causale_id"] not in (None, "") and "causale_id" not in errors:
        if causale is None:
            errors["causale_id"] = "Causale non valida"
        else:
            kind = causale.value_kind
            clean["causale_id"] = causale.id
    cval = raw["causale_value"]
    clean["causale_value"] = None
    if kind == "eur":
        if not cval:
            errors["causale_value"] = "Prezzo €: inserisci l'importo"
        else:
            clean["causale_value"] = _eur_cent(
                cval, "causale_value", errors, "L'importo deve essere maggiore di 0"
            )
    elif kind == "percent":
        if not cval:
            errors["causale_value"] = "Sconto %: inserisci la percentuale"
        else:
            clean["causale_value"] = _pct_bp(cval, "causale_value", errors)
    elif cval:
        errors["causale_value"] = "Questa causale non prevede un valore"

    # Date
    clean["o_data"] = _date(raw["o_data"], "o_data", errors)
    clean["r_data"] = _date(raw["r_data"], "r_data", errors)

    # Unità di misura e quantità
    for um_f, qta_f, um_col, qta_col in (
        ("o_um", "o_qta", "o_um", "o_qta_milli"),
        ("r_um", "r_qta", "r_um", "r_qta_milli"),
    ):
        um = raw[um_f]
        if um and um not in ("cf", "kg"):
            errors[um_f] = "U.M. ammesse: cf o kg"
            um = ""
        clean[um_col] = um or None
        clean[qta_col] = _qta_milli(um, raw[qta_f], qta_f, errors)
        if raw[qta_f] and not um and um_f not in errors and qta_f not in errors:
            errors[um_f] = "Scegli l'unità di misura (cf o kg)"

    # Rivendita
    riv_filled = any(raw[f] for f in RIV_FIELDS)
    if causale is not None and causale.richiede_rivendita:
        for f in RIV_REQUIRED:
            if not raw[f]:
                errors[f] = RIV2REQ
    elif riv_filled:
        for f in RIV_REQUIRED:
            if not raw[f]:
                errors[f] = RIVREQ
    clean["r_prezzo_listino"] = 0
    if is_listino(raw["r_prezzo"]):
        clean["r_prezzo_cent"] = None
        clean["r_prezzo_listino"] = 1
    elif raw["r_prezzo"] and not any(ch.isdigit() for ch in raw["r_prezzo"]):
        errors["r_prezzo"] = "Scrivi un importo (es. 3,50) oppure «listino»"
        clean["r_prezzo_cent"] = None
    else:
        clean["r_prezzo_cent"] = _eur_cent(
            raw["r_prezzo"], "r_prezzo", errors, "Il prezzo deve essere maggiore di 0"
        )
    clean["r_sconto_bp"] = _pct_bp(raw["r_sconto"], "r_sconto", errors)

    # Copia DDT firmato
    ddt = raw["ddt_firm"]
    if ddt and ddt not in ("si", "no"):
        errors["ddt_firm"] = "Valori ammessi: si, no"
    clean["ddt_firmato"] = ddt or None

    return clean, errors


# ---------------------------------------------------------------- formato in uscita


def _fmt_dec(value: int | None, scale: int) -> str:
    if value is None:
        return ""
    d = Decimal(value) / scale
    s = format(d.normalize(), "f")
    return s


def row_to_api(row: dict[str, Any]) -> dict[str, Any]:
    """Converte una riga del database nel formato dell'API (numeri come stringhe con punto)."""
    kind = row.get("causale_value_kind") or "none"
    cval = ""
    if row.get("causale_value") is not None:
        cval = f"{Decimal(row['causale_value']) / 100:.2f}" if kind == "eur" else _fmt_dec(row["causale_value"], 100)
    inviata = row.get("invio_id") is not None
    return {
        "id": row["id"],
        "status": row["status"],
        "row_version": row["row_version"],
        "correction_note": row.get("correction_note"),
        "created_by": {"id": row["created_by"], "display_name": row.get("created_by_name")},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "validated_at": row.get("validated_at"),
        # Blocco Protocollo A-G (sola lettura)
        "invio_effettuato": inviata,
        "data_invio": row.get("data_invio"),
        "invio_prog": row.get("invio_prog"),
        "settimana": row.get("settimana"),
        "mese": row.get("mese"),
        "agente": row.get("agente"),
        # Blocco origine K-R
        "o_cod": row["o_codice_cliente"],
        "o_den": row["o_denominazione"],
        "o_doc": row["o_documento"],
        "o_data": row["o_data"],
        "causale_id": row["causale_id"],
        "causale_label": row.get("causale_label"),
        "causale_value_kind": kind,
        "causale_value": cval,
        "o_prod": row["prodotto"],
        "o_um": row["o_um"],
        "o_qta": _fmt_dec(row["o_qta_milli"], 1000),
        "o_allegato_n": row.get("o_allegato_n"),
        # scansione del documento annotato (campo «Allegato PTF»)
        "allegato": ({"id": row["allegato_id"], "nome": row.get("allegato_nome"),
                      "pagine": row.get("allegato_pagine"), "bytes": row.get("allegato_bytes"),
                      "bytes_originale": row.get("allegato_bytes_originale")}
                     if row.get("allegato_id") is not None else None),
        # Blocco rivendita T-AA
        "r_cod": row.get("r_codice_cliente") or "",
        "r_den": row.get("r_denominazione") or "",
        "r_doc": row.get("r_documento") or "",
        "r_data": row.get("r_data") or "",
        "r_um": row.get("r_um") or "",
        "r_qta": _fmt_dec(row.get("r_qta_milli"), 1000),
        "r_prezzo": (LISTINO if row.get("r_prezzo_listino")
                     else f"{Decimal(row['r_prezzo_cent']) / 100:.2f}" if row.get("r_prezzo_cent") is not None else ""),
        "r_prezzo_listino": bool(row.get("r_prezzo_listino")),
        "r_sconto": _fmt_dec(row.get("r_sconto_bp"), 100),
        "r_allegati_n": row.get("r_allegati_n"),
        "r_allegato": ({"id": row["r_allegato_id"], "nome": row.get("r_allegato_nome"),
                        "pagine": row.get("r_allegato_pagine"), "bytes": row.get("r_allegato_bytes"),
                        "bytes_originale": row.get("r_allegato_bytes_originale")}
                       if row.get("r_allegato_id") is not None else None),
        # Note e DDT AC-AE
        "note": row.get("altre_note") or "",
        "ddt_n": row.get("ddt_rivendita_n") or "",
        "ddt_firm": row.get("ddt_firmato") or "",
    }
