"""Compressione delle scansioni caricate nel campo «Allegato PTF».

Un file (JPG, PNG, PDF, HEIC, WebP) diventa una o più pagine JPEG pronte per lo schermo
e per la stampa su A4:

* tipo reale riconosciuto dai primi byte (non dal nome né dal Content-Type) e aperto solo
  con il decodificatore di quel tipo; nei PDF nessun contenuto attivo (niente moduli né
  JavaScript: le pagine vengono solo disegnate);
* ogni pagina ridotta a circa 150 dpi su A4 (lato lungo al massimo 1754 px);
* documento in bianco e nero o quasi → scala di grigi con fondo pulito (via ombre e carta
  grigia delle foto da telefono): pesa poco e si legge meglio; se ci sono segni colorati
  (penna rossa o blu, timbri) resta a colori;
* JPEG senza metadati (niente EXIF, niente posizione GPS delle foto), qualità abbassata
  solo se la pagina supera il tetto di peso.

Le pagine si elaborano una alla volta. Questo modulo gira nel processo separato
``app.scan_worker`` (con un tetto di memoria e di tempo), mai nel processo del server.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PAGES = 10
# immagini di partenza: oltre questi pixel il file viene rifiutato (foto da 200 MP o «bombe»)
MAX_SOURCE_PIXELS = 60_000_000
# PNG, WebP e HEIC si decodificano a piena risoluzione (4 byte a pixel e copie di lavoro):
# tetto più basso, per restare sotto il limite di memoria del processo di compressione
MAX_SOURCE_PIXELS_FULL = 30_000_000
# A4 a 150 dpi: 1240 × 1754
BOX_SHORT, BOX_LONG = 1240, 1754
TARGET_PAGE_BYTES = 220 * 1024
MAX_PAGE_BYTES = 300 * 1024
Q_GRAY, Q_COLOR, Q_MIN = 62, 68, 38

HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"}
TIPI = ("jpeg", "png", "pdf", "heic", "webp")


class ScanError(ValueError):
    """Errore da mostrare all'utente così com'è."""


@dataclass
class Pagina:
    jpeg: bytes
    larghezza: int
    altezza: int
    colore: bool


def tipo_reale(data: bytes) -> str | None:
    """Tipo del file dai primi byte (magic bytes)."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in HEIF_BRANDS:
        return "heic"
    return None


# ------------------------------------------------------------------ immagini


def _fit(w: int, h: int) -> tuple[int, int]:
    """Dimensioni finali: dentro un A4 a 150 dpi (verticale o orizzontale), mai ingrandite."""
    bw, bh = (BOX_SHORT, BOX_LONG) if h >= w else (BOX_LONG, BOX_SHORT)
    s = min(1.0, bw / w, bh / h)
    return max(1, round(w * s)), max(1, round(h * s))


def _ha_colore(img) -> bool:
    """True se ci sono segni colorati (penna, timbri, evidenziatore) e non solo nero su carta.

    Si guarda una miniatura del foglio già ripulito (quindi senza dominanti di colore della
    luce): conta i pixel con croma alta (Cb o Cr lontani più di 24 dal grigio).
    """
    from PIL import Image, ImageChops

    t = img.copy()
    t.thumbnail((800, 800), Image.Resampling.BOX)
    _, cb, cr = t.convert("YCbCr").split()
    lut = [255 if abs(v - 128) > 24 else 0 for v in range(256)]
    hits = ImageChops.lighter(cb.point(lut), cr.point(lut)).histogram()[255]
    return hits > 0.0008 * t.width * t.height


# livelli: nero più pieno e carta bianca (comprime molto meglio)
_LEVELS = [0 if v < 24 else 255 if v > 228 else round((v - 24) * 255 / 204) for v in range(256)]


def _pulisci(ch):
    """Un canale (L) con il fondo reso bianco uniforme: divide per una stima della carta.

    Toglie ombre, carta grigia o ingiallita e la dominante della luce delle foto da telefono.
    """
    from PIL import ImageFilter, ImageMath

    w, h = ch.size
    k = 8
    small = ch.reduce(k) if min(w, h) >= 16 * k else ch.copy()
    # la carta è il valore più chiaro nei dintorni: il testo sparisce, resta il fondo
    bg = small.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(3))
    # sotto 140 non è ombra ma contenuto (loghi, riquadri scuri): non va schiarito
    bg = bg.point(lambda v: max(v, 140)).resize((w, h), resample=1)
    flat = ImageMath.lambda_eval(
        lambda a: a["convert"](a["min"](a["float"](a["c"]) * 255.0 / a["float"](a["bg"]), 255.0), "L"),
        c=ch, bg=bg,
    )
    return flat


def _jpeg(img, colore: bool) -> tuple[bytes, int, int]:
    q = Q_COLOR if colore else Q_GRAY
    while True:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q, optimize=True, subsampling=2 if colore else 0)
        size = buf.tell()
        if size <= TARGET_PAGE_BYTES or q <= Q_MIN:
            break
        q -= 8
    if size > MAX_PAGE_BYTES:
        # pagina molto fitta (es. foto): si riduce ancora un poco la risoluzione
        w, h = img.size
        smaller = img.resize((round(w * 0.82), round(h * 0.82)), resample=3)
        buf = io.BytesIO()
        smaller.save(buf, "JPEG", quality=Q_MIN, optimize=True, subsampling=2 if colore else 0)
        return buf.getvalue(), smaller.width, smaller.height
    return buf.getvalue(), img.width, img.height


def comprimi_immagine(img) -> Pagina:
    """Una pagina (immagine PIL già orientata) → JPEG compresso."""
    from PIL import Image

    # prima di tutto si riduce (fattore intero, poca memoria): le conversioni sotto lavorano
    # già sull'immagine piccola
    if img.mode == "P":
        img = img.convert("RGBA" if "transparency" in img.info else "RGB")
    tw, th = _fit(*img.size)
    factor = min(img.width // tw, img.height // th)
    if factor >= 2 and img.mode in ("RGB", "RGBA", "L", "LA"):
        img = img.reduce(factor)
    if img.mode in ("RGBA", "LA", "PA"):
        # trasparenza su fondo bianco, come sulla carta
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.getchannel("A"))
        img = base
    elif img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    size = _fit(*img.size)
    if size != img.size:
        img = img.resize(size, resample=Image.Resampling.LANCZOS, reducing_gap=3.0)
    if img.mode == "L":
        out, colore = _pulisci(img), False
    else:
        flat = Image.merge("RGB", [_pulisci(c) for c in img.split()])
        colore = _ha_colore(flat)
        out = flat if colore else flat.convert("L")
        del flat
    out = out.point(_LEVELS * (3 if colore else 1))
    jpeg, w, h = _jpeg(out, colore)
    return Pagina(jpeg, w, h, colore)


def _apri_immagine(data: bytes, tipo: str):
    from PIL import Image, ImageOps

    if tipo == "heic":
        try:
            from pillow_heif import register_heif_opener
        except ImportError:
            raise ScanError("Le foto HEIC non sono supportate su questo server: salva la foto in JPG") from None
        register_heif_opener()
    fmt = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "heic": "HEIF"}[tipo]
    Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
    try:
        img = Image.open(io.BytesIO(data), formats=[fmt])
        w, h = img.size
        limit = MAX_SOURCE_PIXELS if tipo == "jpeg" else MAX_SOURCE_PIXELS_FULL
        if w * h > limit or w < 16 or h < 16:
            raise ScanError("Immagine troppo grande o troppo piccola")
        if tipo == "jpeg":
            # decodifica già ridotta (1/2, 1/4, 1/8): molta meno memoria per le foto grandi
            img.draft("RGB", (BOX_SHORT, BOX_SHORT))
        img.load()
        # orientamento delle foto: sul posto, senza una seconda copia a piena risoluzione
        ImageOps.exif_transpose(img, in_place=True)
    except ScanError:
        raise
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError, Image.UnidentifiedImageError):
        raise ScanError("Immagine non leggibile o danneggiata") from None
    return img


def _pagine_pdf(data: bytes):
    import pypdfium2 as pdfium

    try:
        doc = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        msg = str(exc).lower()
        if "password" in msg:
            raise ScanError("Il PDF è protetto da password: caricane una copia senza protezione") from None
        raise ScanError("PDF non leggibile o danneggiato") from None
    try:
        n = len(doc)
        if n < 1:
            raise ScanError("Il PDF non ha pagine")
        if n > MAX_PAGES:
            raise ScanError(f"Il PDF ha {n} pagine: al massimo {MAX_PAGES} per allegato")
        for i in range(n):
            page = doc[i]
            try:
                w_pt, h_pt = page.get_size()
                if w_pt <= 0 or h_pt <= 0:
                    raise ScanError("PDF con una pagina non valida")
                # 150 dpi su A4: stessa scatola delle immagini, mai oltre 200 dpi reali
                bw, bh = (BOX_SHORT, BOX_LONG) if h_pt >= w_pt else (BOX_LONG, BOX_SHORT)
                scale = min(bw / w_pt, bh / h_pt, 200 / 72)
                # niente moduli: si disegna solo il contenuto della pagina
                bitmap = page.render(scale=scale, may_draw_forms=False)
                try:
                    img = bitmap.to_pil()
                    yield img.convert("RGB") if img.mode != "RGB" else img
                finally:
                    bitmap.close()
            finally:
                page.close()
    finally:
        doc.close()


def elabora(data: bytes) -> tuple[str, list[Pagina]]:
    """File caricato → (tipo, pagine compresse). Solleva ScanError con un messaggio per l'utente."""
    if not data:
        raise ScanError("File vuoto")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ScanError(f"File troppo grande: al massimo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    tipo = tipo_reale(data)
    if tipo is None:
        raise ScanError("Formato non ammesso: carica una foto o scansione JPG, PNG, HEIC o un PDF")
    if tipo == "pdf":
        pagine = []
        for img in _pagine_pdf(data):
            pagine.append(comprimi_immagine(img))
            del img
        return tipo, pagine
    img = _apri_immagine(data, tipo)
    return tipo, [comprimi_immagine(img)]
