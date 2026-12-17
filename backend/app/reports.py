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
from typing import Any, Callable, Iterable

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


def fmt_prezzo(r: dict[str, Any]) -> str:
    """Prezzo della rivendita: importo, oppure «listino» se manca ancora (riga non validata)."""
    if r.get("r_prezzo_listino"):
        return "listino"
    return fmt_eur(r.get("r_prezzo_cent"))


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
    """PDF principale dell'invio. Se ci sono scansioni, una riga sotto il titolo rimanda al
    secondo allegato (stesso ordine delle righe, numero «N.»)."""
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
    n_scan = len(gruppi_scansioni(rows))
    if n_scan:
        pdf.set_text_color(0, 70, 140)
        pdf.cell(0, 5, f"Scansioni dei documenti: {n_scan} nel secondo allegato ({nome_pdf_allegati(info)}), "
                       "nello stesso ordine delle righe; ogni pagina riporta il numero N. della riga.",
                 new_x="LMARGIN", new_y="NEXT")
        senza = numeri_senza_scansione(rows)
        if senza:
            pdf.set_text_color(170, 60, 0)
            pdf.cell(0, 5, "Documenti senza scansione: N. " + ", ".join(str(n) for n in senza),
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
            x.cell(fmt_prezzo(r), align="RIGHT")
            x.cell(fmt_pct(r.get("r_sconto_bp")), align="RIGHT")
            x.cell(str(r.get("r_allegati_n") or ""))
            if extra:
                y = t.row(style=st)
                y.cell("   ·   ".join(extra), colspan=15, align="LEFT", style=note_style)
    return bytes(pdf.output())


# ------------------------------------------------------------------ PDF delle scansioni


def gruppi_scansioni(rows: list[dict[str, Any]]) -> list[tuple[int, str, list[dict[str, Any]]]]:
    """Scansioni nell'ordine in cui compaiono nel PDF principale: riga dopo riga, dall'alto in
    basso, prima il documento del cliente di origine (colonna R) e poi quello della rivendita
    (colonna AA), come la numerazione «N.».

    Restituisce (id allegato, "o" origine | "r" rivendita, righe che la usano), ordinati per il
    numero più basso fra quelle righe. Ogni scansione compare una volta sola; le altre righe
    dello stesso documento che la condividono sono elencate con lei.
    """
    order: list[tuple[int, str]] = []
    groups: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for r in rows:
        for kind, col in (("o", "allegato_id"), ("r", "r_allegato_id")):
            aid = r.get(col)
            if aid is None:
                continue
            key = (aid, kind)
            if key not in groups:
                groups[key] = []
                order.append(key)
            if r not in groups[key]:
                groups[key].append(r)

    def first_n(key: tuple[int, str]) -> float:
        col = "o_allegato_n" if key[1] == "o" else "r_allegati_n"
        nums = [r[col] for r in groups[key] if r.get(col) is not None]
        return min(nums) if nums else float("inf")

    # ordine dei numeri «N.»/«All.» del PDF principale (a parità, ordine di apparizione)
    order = sorted(order, key=lambda k: (first_n(k), order.index(k)))
    return [(aid, kind, groups[(aid, kind)]) for aid, kind in order]


def scansioni_mancanti(rows: list[dict[str, Any]]) -> dict[str, list[int]]:
    """Righe senza scansione: id delle righe senza Allegato PTF e di quelle con rivendita senza
    il suo allegato (per segnalarle a operatore e amministratore)."""
    return {
        "origine": [r["id"] for r in rows if r.get("allegato_id") is None],
        "rivendita": [r["id"] for r in rows if has_rivendita(r) and r.get("r_allegato_id") is None],
    }


def numeri_senza_scansione(rows: list[dict[str, Any]]) -> list[int]:
    """Numeri «N.» / «All.» dei documenti senza scansione, per il PDF principale.

    Un numero è coperto se almeno una delle righe che lo condividono (stesso documento) ha la
    scansione."""
    tutti, coperti = set(), set()
    for r in rows:
        for n, aid, conta in ((r.get("o_allegato_n"), r.get("allegato_id"), True),
                              (r.get("r_allegati_n"), r.get("r_allegato_id"), has_rivendita(r))):
            if n is None or not conta:
                continue
            tutti.add(n)
            if aid is not None:
                coperti.add(n)
    return sorted(tutti - coperti)


def nome_pdf_allegati(info: InvioInfo) -> str:
    return f"registro-anomalie-invio-{info.anno}-{info.prog:03d}-scansioni.pdf"


def build_allegati_pdf(info: InvioInfo, rows: list[dict[str, Any]], load_pages: Callable[[int], list[dict[str, Any]]],
                       *, anteprima: bool = False) -> bytes | None:
    """Secondo allegato dell'email: le scansioni dei documenti, nello stesso ordine delle righe.

    Ogni pagina riporta in alto il numero «N.» della riga nel PDF principale, cliente e
    documento, così chi legge la riga N trova il documento senza cercarlo. I JPEG salvati
    entrano nel PDF così come sono (nessuna nuova compressione).
    """
    from fpdf import FPDF

    groups = gruppi_scansioni(rows)
    if not groups:
        return None
    title = f"Registro anomalie · Invio prog. {info.prog} del {fmt_date(info.data_invio)} · scansioni dei documenti"
    if anteprima:
        title = f"ANTEPRIMA · {title}"

    class Doc(FPDF):
        def footer(self):
            self.set_y(-8)
            self.set_font("carlito", size=7.5)
            self.set_text_color(90, 90, 90)
            self.cell(0, 4, title, align="L")
            self.set_x(self.l_margin)
            self.cell(0, 4, f"Foglio {self.page_no()} di {{nb}}", align="R")

    pdf = Doc(unit="mm", format="A4")
    pdf.set_title(title)
    pdf.set_author("Registro Anomalie")
    pdf.set_creator("Registro Anomalie")
    pdf.add_font("carlito", "", str(FONT_DIR / "Carlito-Regular.ttf"))
    pdf.add_font("carlito", "B", str(FONT_DIR / "Carlito-Bold.ttf"))
    pdf.set_margins(8, 8, 8)
    pdf.set_auto_page_break(False)
    pdf.alias_nb_pages()

    def fit(text: str, width: float) -> str:
        if pdf.get_string_width(text) <= width:
            return text
        while text and pdf.get_string_width(text + "…") > width:
            text = text[:-1]
        return text + "…"

    for aid, kind, group in groups:
        first = group[0]
        if kind == "o":
            nums = sorted({r["o_allegato_n"] for r in group if r.get("o_allegato_n") is not None})
            head = (f"Cliente {first['o_codice_cliente']} {first['o_denominazione']}  ·  "
                    f"Documento {first['o_documento']} del {fmt_date(first['o_data'], '%y')}")
            docs = {(r["o_codice_cliente"], r["o_documento"]) for r in group}
        else:
            nums = sorted({r["r_allegati_n"] for r in group if r.get("r_allegati_n") is not None})
            doc = first.get("r_documento")
            head = (f"Rivendita a {first.get('r_codice_cliente') or ''} {first.get('r_denominazione') or ''}"
                    + (f"  ·  Documento {doc}" if doc else "")
                    + (f" del {fmt_date(first.get('r_data'), '%y')}" if first.get("r_data") else ""))
            docs = {(r.get("r_codice_cliente"), r.get("r_documento")) for r in group}
        # stesso nome della colonna del PDF principale: «N.» per l'origine, «All.» per la rivendita
        pref = "N. " if kind == "o" else "All. "
        n_txt = pref + (", ".join(str(n) for n in nums) if nums else "–")
        if len(docs) > 1:
            head += f"  (+{len(docs) - 1} altri documenti con questa scansione)"
        if kind == "o":
            dettaglio = "   ·   ".join(
                f"{causale_text(r)}: {r['prodotto']} {fmt_num(r['o_qta_milli'], r['o_um'])}" for r in group)
        else:
            dettaglio = "   ·   ".join(
                f"{r['prodotto']} {fmt_num(r.get('r_qta_milli'), r.get('r_um'))} a {fmt_prezzo(r)}"
                + (f" sconto {fmt_pct(r.get('r_sconto_bp'))}" if r.get("r_sconto_bp") else "")
                + f" (origine: cliente {r['o_codice_cliente']}, doc. {r['o_documento']})" for r in group)
        pages = load_pages(aid)
        for p in pages:
            landscape = p["w"] > p["h"]
            pdf.add_page(orientation="L" if landscape else "P")
            pdf.set_fill_color(255, 242, 128)
            pdf.rect(pdf.l_margin, 8, pdf.epw, 13, style="F")
            pdf.set_xy(pdf.l_margin + 1.5, 8.6)
            pdf.set_font("carlito", "B", 15)
            pdf.set_text_color(122, 0, 0)
            nw = pdf.get_string_width(n_txt) + 4
            pdf.cell(nw, 7, n_txt)
            pdf.set_font("carlito", "B", 10.5)
            pdf.set_text_color(20, 20, 20)
            pag = f"pagina {p['n']} di {len(pages)}" if len(pages) > 1 else ""
            pw = pdf.get_string_width(pag) + 2 if pag else 0
            pdf.cell(pdf.epw - nw - pw - 3, 7, fit(head, pdf.epw - nw - pw - 4))
            if pag:
                pdf.set_font("carlito", "", 9)
                pdf.cell(pw, 7, pag, align="R")
            pdf.set_xy(pdf.l_margin + 1.5 + nw, 14.6)
            pdf.set_font("carlito", "", 8.5)
            pdf.set_text_color(60, 60, 60)
            pdf.cell(pdf.epw - nw - 3, 5, fit(dettaglio, pdf.epw - nw - 4))
            # immagine: tutta la larghezza utile, proporzioni mantenute
            top, bottom = 23.0, pdf.h - 10.0
            box_w, box_h = pdf.epw, bottom - top
            s = min(box_w / p["w"], box_h / p["h"])
            w, h = p["w"] * s, p["h"] * s
            x = pdf.l_margin + (box_w - w) / 2
            pdf.image(io.BytesIO(p["jpeg"]), x=x, y=top, w=w, h=h)
            pdf.set_draw_color(190, 190, 190)
            pdf.set_line_width(0.2)
            pdf.rect(x, top, w, h)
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
        "listino": F(**hair, align="right", italic=True, font_color="#B45A00"),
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
        if r.get("r_prezzo_listino"):
            # riga non ancora validata (export «tutte»): testo fisso, allineato come un importo
            ws.write_string(n, c, "listino", f["listino"])
        elif pz is not None:
            ws.write_number(n, c, float(Decimal(pz) / 100), f["eur"])
        else:
            ws.write_blank(n, c, None, f["eur"])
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
