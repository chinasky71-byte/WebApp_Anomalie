"""Documenti generati dal registro: PDF dell'invio (A4 orizzontale) ed export Excel.

* PDF: allegato dell'email a FILENI, leggibile a schermo e in stampa (fpdf2, puro Python).
* XLSX: stessa struttura del foglio «Registro Protocollo» di REGISTRO ANOMALIE 2026.xlsx
  (colori, font, larghezze, formati), senza le colonne nascoste D, H, I, J (XlsxWriter).

Nessuna formula: ogni testo è scritto come stringa, quindi un valore che inizia con «=»,
«+», «-» o «@» resta testo (niente Excel/CSV formula injection).
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre"]
FONT_DIR = Path(__file__).resolve().parent / "assets" / "fonts"


# ------------------------------------------------------------------ formati comuni


def _d(iso: str | None) -> date | None:
    if not iso:
        return None
    return date.fromisoformat(iso[:10])


def fmt_date(iso: str | None, year: str = "%Y") -> str:
    d = _d(iso)
    return d.strftime("%d/%m/" + year) if d else ""


def fmt_num(milli: int | None, um: str | None) -> str:
    """Quantità in millesimi → «11,222 kg» / «4 cf»."""
    if milli is None:
        return ""
    if um == "cf":
        return f"{milli // 1000} cf"
    v = format((Decimal(milli) / 1000).normalize(), "f").replace(".", ",")
    return f"{v} kg" if um == "kg" else v


def fmt_eur(cent: int | None) -> str:
    if cent is None:
        return ""
    s = f"{Decimal(cent) / 100:,.2f}"  # 1,234.50
    return "€ " + s.replace(",", "§").replace(".", ",").replace("§", ".")


def fmt_pct(bp: int | None) -> str:
    if bp is None:
        return ""
    return format((Decimal(bp) / 100).normalize(), "f").replace(".", ",") + "%"


def causale_text(row: dict[str, Any]) -> str:
    """Testo della colonna Causale: con «Prezzo €» e «Sconto %» il valore entra nel testo."""
    label = row.get("causale_label") or ""
    kind = row.get("causale_value_kind") or "none"
    v = row.get("causale_value")
    if v is None or kind == "none":
        return label
    if kind == "eur":
        return f"Prezzo {fmt_eur(v)}"
    return f"Sconto {fmt_pct(v)}"


def ddt_text(v: str | None) -> str:
    return {"si": "Sì", "no": "No"}.get(v or "", "")


def has_rivendita(row: dict[str, Any]) -> bool:
    return bool(row.get("r_codice_cliente") or row.get("r_denominazione"))


def numera_allegati(rows: list[dict[str, Any]]) -> dict[int, tuple[int, int | None]]:
    """Numeri progressivi degli allegati di un invio (colonne R e AA).

    Come nel registro: un numero per ogni documento distinto, nell'ordine delle righe; le
    righe dello stesso documento (stesso cliente e numero) condividono il numero. La
    rivendita prende il numero successivo, condiviso tra le righe dello stesso DDT di rivendita.
    """
    n = 0
    seen: dict[tuple, int] = {}
    out: dict[int, tuple[int, int | None]] = {}
    for r in rows:
        ko = ("o", r["o_codice_cliente"], r["o_documento"])
        if ko not in seen:
            n += 1
            seen[ko] = n
        rn = None
        if has_rivendita(r):
            kr = ("r", r.get("r_codice_cliente"), r.get("r_documento") or f"riga-{r['id']}")
            if kr not in seen:
                n += 1
                seen[kr] = n
            rn = seen[kr]
        out[r["id"]] = (seen[ko], rn)
    return out


@dataclass
class InvioInfo:
    prog: int
    anno: int
    data_invio: str  # YYYY-MM-DD
    settimana: int
    mese: int


def invio_info(prog: int, when: date) -> InvioInfo:
    iso = when.isocalendar()
    return InvioInfo(prog=prog, anno=when.year, data_invio=when.isoformat(), settimana=iso[1], mese=when.month)


# ------------------------------------------------------------------ PDF


def build_pdf(info: InvioInfo, rows: list[dict[str, Any]], *, anteprima: bool = False) -> bytes:
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    title = f"Registro anomalie · Invio prog. {info.prog} del {fmt_date(info.data_invio)}"
    if anteprima:
        title = f"ANTEPRIMA · {title}"
    generated = datetime.now(timezone.utc).astimezone().strftime("%d/%m/%Y %H:%M")

    class Doc(FPDF):
        def footer(self):
            self.set_y(-9)
            self.set_font("carlito", size=7.5)
            self.set_text_color(90, 90, 90)
            self.cell(0, 5, f"{title} · generato il {generated}", align="L")
            self.set_x(self.l_margin)
            self.cell(0, 5, f"Pagina {self.page_no()} di {{nb}}", align="R")

    pdf = Doc(orientation="L", unit="mm", format="A4")
    pdf.set_title(title)
    pdf.set_author("Registro Anomalie")
    pdf.set_creator("Registro Anomalie")
    pdf.add_font("carlito", "", str(FONT_DIR / "Carlito-Regular.ttf"))
    pdf.add_font("carlito", "B", str(FONT_DIR / "Carlito-Bold.ttf"))
    pdf.set_margins(8, 8, 8)
    pdf.set_auto_page_break(True, margin=12)
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.set_font("carlito", "B", 15)
    pdf.set_text_color(30, 42, 36)
    pdf.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("carlito", "", 10)
    pdf.set_text_color(60, 60, 60)
    n_riv = sum(1 for r in rows if has_rivendita(r))
    pdf.cell(0, 6, f"Settimana {info.settimana} · {MESI[info.mese - 1]} {info.anno} · "
                   f"{len(rows)} {'riga' if len(rows) == 1 else 'righe'}"
                   + (f", di cui {n_riv} con rivendita" if n_riv else ""),
             new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    if not rows:
        pdf.set_font("carlito", "", 11)
        pdf.cell(0, 8, "Nessuna riga.")
        return bytes(pdf.output())

    #         N.  Cod  Denom Doc  Data Caus Prod Qta | Cod Denom Doc Data Qta Prezzo Sconto All
    widths = (8, 14, 31, 16, 14, 36, 24, 17, 14, 27, 17, 14, 16, 14, 11, 8)  # = 281 mm
    yellow = (255, 242, 128)
    dark_red = (122, 0, 0)
    head = FontFace(family="carlito", emphasis="B", size_pt=8, color=dark_red, fill_color=yellow)
    group = FontFace(family="carlito", emphasis="B", size_pt=8.5, color=(30, 30, 30), fill_color=(255, 230, 80))
    body = FontFace(family="carlito", size_pt=8.5, color=(20, 20, 20))
    zebra = FontFace(family="carlito", size_pt=8.5, color=(20, 20, 20), fill_color=(244, 245, 247))
    note_style = FontFace(family="carlito", size_pt=8, color=(0, 70, 140))

    pdf.set_font("carlito", size=8.5)
    pdf.set_draw_color(170, 170, 170)
    pdf.set_line_width(0.15)
    with pdf.table(col_widths=widths, width=pdf.epw, text_align="CENTER", line_height=4.2,
                   num_heading_rows=2, headings_style=head, padding=(0.8, 0.8)) as t:
        g = t.row()
        g.cell("Anomalia · cliente di origine", colspan=8, style=group)
        g.cell("Rivendita · secondo cliente", colspan=8, style=group)
        h = t.row()
        for lbl in ("N.", "Codice cliente", "Denominazione cliente", "Documento", "Data", "Causale",
                    "Descrizione prodotto", "Q.tà", "Codice cliente", "Denominazione cliente",
                    "Documento", "Data", "Quantità", "Prezzo", "Sconto", "All."):
            h.cell(lbl)
        for i, r in enumerate(rows):
            st = zebra if i % 2 else body
            extra = []
            if r.get("altre_note"):
                extra.append(f"Note: {r['altre_note']}")
            if r.get("ddt_rivendita_n"):
                extra.append(f"N° DDT rivendita: {r['ddt_rivendita_n']}")
            if r.get("ddt_firmato"):
                extra.append(f"Copia DDT rivendita firmato: {ddt_text(r['ddt_firmato'])}")
            x = t.row(style=st)
            # con la riga delle note, il numero occupa due righe: così non si separano a fine pagina
            x.cell(str(r.get("o_allegato_n") or ""), rowspan=2 if extra else 1)
            x.cell(r["o_codice_cliente"])
            x.cell(r["o_denominazione"], align="LEFT")
            x.cell(r["o_documento"])
            x.cell(fmt_date(r["o_data"], "%y"))
            x.cell(causale_text(r), align="LEFT")
            x.cell(r["prodotto"])
            x.cell(fmt_num(r["o_qta_milli"], r["o_um"]), align="RIGHT")
            x.cell(r.get("r_codice_cliente") or "")
            x.cell(r.get("r_denominazione") or "", align="LEFT")
            x.cell(r.get("r_documento") or "")
            x.cell(fmt_date(r.get("r_data"), "%y"))
            x.cell(fmt_num(r.get("r_qta_milli"), r.get("r_um")), align="RIGHT")
            x.cell(fmt_eur(r.get("r_prezzo_cent")), align="RIGHT")
            x.cell(fmt_pct(r.get("r_sconto_bp")), align="RIGHT")
            x.cell(str(r.get("r_allegati_n") or ""))
            if extra:
                y = t.row(style=st)
                y.cell("   ·   ".join(extra), colspan=15, align="LEFT", style=note_style)
    return bytes(pdf.output())


# ------------------------------------------------------------------ XLSX


# (colonna originale, intestazione, larghezza) – senza le colonne nascoste D, H, I, J
XLSX_COLS = [
    ("A", "Invio Effettuato", 7.2), ("B", "Data invio FILENI", 10.1), ("C", "Invio prog.", 6.0),
    ("E", "Sett.", 6.2), ("F", "MESE", 6.1), ("G", "Agente", 3.9),
    ("K", "Codice Cliente", 6.4), ("L", "Denominazione Cliente", 27.0), ("M", "Documento", 8.6),
    ("N", "data", 9.5), ("O", "Causale", 32.1), ("P", "Descrizione Prodotto", 17.1), ("Q", "Q.ta", 9.2),
    ("R", "Allegato PTF", 3.9), ("S", None, 3.0),
    ("T", "Codice Cliente", 9.5), ("U", "Denominazione Cliente", 26.7), ("V", "Documento", 13.5),
    ("W", "data", 8.5), ("X", "Quantità", 9.6), ("Y", "Prezzo", 6.5), ("Z", "Sconto %", 7.6),
    ("AA", "allegati", 4.9), ("AB", None, 42.4),
    ("AC", "Altre note", 19.6), ("AD", "N° DDT RIVENDITA", 16.1), ("AE", "COPIA DDT RIVENDITA FIRMATO", 23.9),
]


def _code_value(s: str | None):
    """Codici e documenti numerici come numero (come nel foglio originale), altrimenti testo."""
    if not s:
        return None
    if s.isascii() and s.isdigit() and len(s) <= 15 and not (len(s) > 1 and s[0] == "0"):
        return int(s)
    return s


def build_xlsx(rows: Iterable[dict[str, Any]]) -> bytes:
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False,
                                   "strings_to_numbers": False, "strings_to_urls": False})
    ws = wb.add_worksheet("Registro Protocollo")
    base = {"font_name": "Calibri", "font_size": 9, "align": "center", "valign": "vcenter"}

    def F(**kw):
        d = dict(base)
        d.update(kw)
        return wb.add_format(d)

    # --- intestazione (riga 1)
    hb = {"text_wrap": True, "top": 5, "bottom": 5, "left": 1, "right": 1, "font_color": "#FF0000"}
    head = {
        "A": F(**hb, bold=True, font_size=8, bg_color="#99FFCC"),
        "BG": F(**hb, bold=True, bg_color="#CCFFFF"),
        "Y": F(**hb, bg_color="#FFFF00"),
        "YB": F(**hb, bold=True, bg_color="#FFFF00"),
        "YK": F(**dict(hb, font_color="#000000"), bg_color="#FFFF00"),
        "S": F(**hb, bg_color="#000000"),
        "AB": F(top=5, bottom=5),
        "AC": F(**dict(hb, font_color="#0070C0"), bg_color="#FFFF00"),
        "AD": F(**hb, font_name="Cambria", font_size=6, bg_color="#FFFF00"),
        "AE": F(**hb, font_name="Cambria", font_size=6, bold=True, bg_color="#FFFF00"),
    }

    def head_fmt(col: str):
        if col == "A":
            return head["A"]
        if col in ("B", "C", "E", "F", "G"):
            return head["BG"]
        if col == "R":
            return head["YB"]
        if col == "V":
            return head["YK"]
        if col in ("S", "AB", "AC", "AD", "AE"):
            return head[col]
        return head["Y"]

    ws.set_row(0, 30.6)
    for i, (col, title, width) in enumerate(XLSX_COLS):
        ws.set_column(i, i, width)
        if title is None:
            ws.write_blank(0, i, None, head_fmt(col))
        else:
            ws.write_string(0, i, title, head_fmt(col))

    # --- righe
    hair = {"top": 7, "bottom": 7, "left": 7, "right": 7}
    f = {
        "A": F(font_name="Wingdings", font_size=16, bold=True, font_color="#FF0000"),
        "B": F(**hair, num_format=14, bg_color="#CCFFFF"),
        "C": F(**hair, bold=True, bg_color="#CCFFFF"),
        "EF": F(**hair, bg_color="#CCFFFF"),
        "G": F(**hair, bg_color="#CCFFFF"),
        "txt": F(**hair),
        "code": F(**hair, num_format="0"),
        "date": F(**hair, num_format="d-mmm;@"),
        "kg": F(**hair, num_format='#,##0.000" kg"'),
        "cf": F(**hair, num_format='0" cf"'),
        "R": F(**hair, bold=True, bg_color="#FFFF00"),
        "S": F(**hair, bg_color="#000000"),
        "eur": F(**hair, num_format='_-"€ "* #,##0.00_-;"-€ "* #,##0.00_-;_-"€ "* \\-??_-;_-@_-'),
        "pct": F(**hair, num_format="0.00%"),
        "AA": F(**hair, font_color="#FF0000", bg_color="#FFFF00"),
        "AB": F(**hair),
        "AC": F(**hair, font_size=8, font_color="#0070C0", align="left"),
        "AE": F(**hair, font_size=8),
    }

    def qta(r_, c_, milli, um):
        if milli is None:
            ws.write_blank(r_, c_, None, f["txt"])
        elif um == "cf":
            ws.write_number(r_, c_, milli // 1000, f["cf"])
        else:
            ws.write_number(r_, c_, float(Decimal(milli) / 1000), f["kg"])

    def text(r_, c_, s, fmt=None):
        if s in (None, ""):
            ws.write_blank(r_, c_, None, fmt or f["txt"])
        else:
            ws.write_string(r_, c_, str(s), fmt or f["txt"])

    def code(r_, c_, s):
        v = _code_value(s)
        if v is None:
            ws.write_blank(r_, c_, None, f["code"])
        elif isinstance(v, int):
            ws.write_number(r_, c_, v, f["code"])
        else:
            ws.write_string(r_, c_, v, f["txt"])

    def day(r_, c_, iso):
        d = _d(iso)
        if d is None:
            ws.write_blank(r_, c_, None, f["date"])
        else:
            ws.write_datetime(r_, c_, datetime(d.year, d.month, d.day), f["date"])

    n = 0
    for n, r in enumerate(rows, start=1):
        ws.set_row(n, 18.6)
        sent = r.get("invio_id") is not None
        c = 0
        text(n, c, "ü" if sent else None, f["A"]); c += 1
        d = _d(r.get("data_invio"))
        if d:
            ws.write_datetime(n, c, datetime(d.year, d.month, d.day), f["B"])
        else:
            ws.write_blank(n, c, None, f["B"])
        c += 1
        for key, fmt in (("invio_prog", f["C"]), ("settimana", f["EF"]), ("mese", f["EF"])):
            v = r.get(key)
            ws.write_number(n, c, v, fmt) if v is not None else ws.write_blank(n, c, None, fmt)
            c += 1
        text(n, c, r.get("agente"), f["G"]); c += 1
        code(n, c, r["o_codice_cliente"]); c += 1
        text(n, c, r["o_denominazione"]); c += 1
        code(n, c, r["o_documento"]); c += 1
        day(n, c, r["o_data"]); c += 1
        text(n, c, causale_text(r)); c += 1
        text(n, c, r["prodotto"]); c += 1
        qta(n, c, r["o_qta_milli"], r["o_um"]); c += 1
        v = r.get("o_allegato_n")
        ws.write_number(n, c, v, f["R"]) if v is not None else ws.write_blank(n, c, None, f["R"])
        c += 1
        ws.write_blank(n, c, None, f["S"]); c += 1
        code(n, c, r.get("r_codice_cliente")); c += 1
        text(n, c, r.get("r_denominazione")); c += 1
        code(n, c, r.get("r_documento")); c += 1
        day(n, c, r.get("r_data")); c += 1
        qta(n, c, r.get("r_qta_milli"), r.get("r_um")); c += 1
        pz = r.get("r_prezzo_cent")
        ws.write_number(n, c, float(Decimal(pz) / 100), f["eur"]) if pz is not None else ws.write_blank(n, c, None, f["eur"])
        c += 1
        sc = r.get("r_sconto_bp")
        ws.write_number(n, c, float(Decimal(sc) / 10000), f["pct"]) if sc is not None else ws.write_blank(n, c, None, f["pct"])
        c += 1
        v = r.get("r_allegati_n")
        ws.write_number(n, c, v, f["AA"]) if v is not None else ws.write_blank(n, c, None, f["AA"])
        c += 1
        ws.write_blank(n, c, None, f["AB"]); c += 1
        text(n, c, r.get("altre_note"), f["AC"]); c += 1
        text(n, c, r.get("ddt_rivendita_n")); c += 1
        text(n, c, ddt_text(r.get("ddt_firmato")), f["AE"]); c += 1

    last_col = len(XLSX_COLS) - 1
    ws.autofilter(0, 0, max(n, 1), last_col)
    ws.set_landscape()
    ws.set_paper(9)  # A4
    ws.set_zoom(90)
    ws.repeat_rows(0)
    ws.fit_to_pages(1, 0)
    wb.close()
    return buf.getvalue()
