"""Cache del browser per il frontend: index.html ricontrollato, file versionati immutabili."""
from __future__ import annotations

import os
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.frontend import CACHE_IMMUTABLE, etag_matches, mount_frontend

INDEX = (
    '<link rel="stylesheet" href="css/app.css"><script type="module" src="js/app.js"></script>'
    '<a href="#sezione">x</a><a href="https://esempio.it/">y</a><img src="data:image/png;base64,AA">'
)


def _sito(tmp_path):
    (tmp_path / "css").mkdir()
    (tmp_path / "js").mkdir()
    (tmp_path / "index.html").write_text(INDEX, encoding="utf-8")
    (tmp_path / "css" / "app.css").write_text("body{color:red}", encoding="utf-8")
    (tmp_path / "js" / "app.js").write_text("import './api.js';", encoding="utf-8")
    (tmp_path / "js" / "api.js").write_text("export const a = 1;", encoding="utf-8")
    app = FastAPI()
    mount_frontend(app, tmp_path)
    return TestClient(app)


def _versione(html: str) -> str:
    return re.search(r'src="/v/([0-9a-f]{12})/js/app\.js"', html).group(1)


def test_index_riscritto_e_ricontrollato(tmp_path):
    c = _sito(tmp_path)
    r = c.get("/")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    v = _versione(r.text)
    assert f'href="/v/{v}/css/app.css"' in r.text
    # ancore, URL assoluti e data: restano come sono
    assert 'href="#sezione"' in r.text and 'href="https://esempio.it/"' in r.text
    assert 'src="data:image/png' in r.text
    etag = r.headers["etag"]
    r2 = c.get("/", headers={"If-None-Match": etag})
    assert r2.status_code == 304 and r2.content == b""
    assert r2.headers["etag"] == etag and r2.headers["cache-control"] == "no-cache"
    # ETag reso debole da un proxy (es. Cloudflare)
    assert c.get("/index.html", headers={"If-None-Match": "W/" + etag}).status_code == 304


def test_file_versionati_immutabili(tmp_path):
    c = _sito(tmp_path)
    v = _versione(c.get("/").text)
    for p in ("js/app.js", "js/api.js", "css/app.css"):  # anche il modulo importato da app.js
        r = c.get(f"/v/{v}/{p}")
        assert r.status_code == 200, p
        assert r.headers["cache-control"] == CACHE_IMMUTABLE
        assert c.get(f"/v/{v}/{p}", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert c.get(f"/v/{v}/js/manca.js").status_code == 404
    assert c.get(f"/v/{v}/%2e%2e/%2e%2e/etc/passwd").status_code == 404
    assert c.get("/v/NONVALIDA/js/app.js").status_code == 404
    # vecchi URL senza versione: ancora serviti, ma non con la cache lunga
    assert c.get("/js/app.js").headers.get("cache-control") != CACHE_IMMUTABLE


def test_aggiornamento_cambia_gli_url_senza_riavvio(tmp_path):
    c = _sito(tmp_path)
    r = c.get("/")
    v1, etag1 = _versione(r.text), r.headers["etag"]
    f = tmp_path / "js" / "api.js"
    f.write_text("export const a = 2; // aggiornato", encoding="utf-8")
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    r = c.get("/", headers={"If-None-Match": etag1})
    assert r.status_code == 200  # il browser riceve subito il nuovo index.html
    v2 = _versione(r.text)
    assert v2 != v1 and r.headers["etag"] != etag1
    assert "aggiornato" in c.get(f"/v/{v2}/js/api.js").text
    # una scheda aperta prima dell'aggiornamento riceve il file nuovo, ma senza cache lunga
    old = c.get(f"/v/{v1}/js/api.js")
    assert old.status_code == 200 and old.headers["cache-control"] == "no-cache"


def test_etag_matches():
    assert etag_matches('"a", W/"b"', '"b"')
    assert etag_matches("*", '"x"')
    assert not etag_matches(None, '"x"') and not etag_matches('"y"', '"x"')


def test_app_reale_api_no_store_e_frontend_versionato(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    v = re.search(r'src="/v/([0-9a-f]{12})/js/app\.js"', r.text).group(1)
    for p in ("js/app.js", "js/grid.js", "js/admin.js", "css/app.css", "fonts/inter-latin.woff2"):
        a = client.get(f"/v/{v}/{p}")
        assert a.status_code == 200 and a.headers["cache-control"] == CACHE_IMMUTABLE, p
        assert "content-security-policy" in a.headers
    assert client.get("/api/health").headers["cache-control"] == "no-store"


def test_cambio_con_stessa_data_e_dimensione(tmp_path):
    """cp -p, tar, rsync -t: contenuto diverso con stessa data e dimensione."""
    c = _sito(tmp_path)
    v1 = _versione(c.get("/").text)
    f = tmp_path / "js" / "api.js"
    st = f.stat()
    f.write_text("export const b = 1;", encoding="utf-8")  # stessa lunghezza
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert f.stat().st_size == st.st_size
    v2 = _versione(c.get("/").text)
    assert v2 != v1
    assert c.get(f"/v/{v2}/js/api.js").text == "export const b = 1;"


def test_riscrittura_solo_dei_riferimenti_giusti(tmp_path):
    from app.frontend import Frontend

    (tmp_path / "index.html").write_text(
        '<div data-href="x" data-src="y"></div><a href="?q=1">q</a><img src="img/a.svg">', encoding="utf-8"
    )
    (tmp_path / "README.md").write_text("doc", encoding="utf-8")
    (tmp_path / ".nascosto").write_text("segreto", encoding="utf-8")
    fe = Frontend(tmp_path)
    v = fe.refresh()
    html = fe._index.decode()
    assert 'data-href="x"' in html and 'data-src="y"' in html and 'href="?q=1"' in html
    assert f'src="/v/{v}/img/a.svg"' in html
    app = FastAPI()
    mount_frontend(app, tmp_path)
    c = TestClient(app)
    assert c.get(f"/v/{v}/README.md").status_code == 404
    assert c.get(f"/v/{v}/.nascosto").status_code == 404
