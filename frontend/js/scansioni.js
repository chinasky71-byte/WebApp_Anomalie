// Scansioni dei documenti nelle colonne R «Allegato PTF» (cliente di origine) e AA «allegati»
// (rivendita, file distinto): caricamento, anteprima, sostituzione, rimozione, avvisi.
// Il server comprime il file (A4 a 150 dpi, grigio se il documento è in bianco e nero) e
// restituisce pagine e pesi; la riga si salva con l'id dell'allegato.
import { api, get, ApiError } from './api.js';

const MAX_BYTES = 20 * 1024 * 1024;
const ACCEPT = '.jpg,.jpeg,.png,.pdf,.heic,.heif,.webp,image/jpeg,image/png,image/heic,image/heif,image/webp,application/pdf';
// campo della griglia → blocco ('o' origine, 'r' rivendita)
export const ATT_KEYS = { all_o: 'o', all_r: 'r' };
const NOME = { o: 'del documento (Allegato PTF)', r: 'della rivendita (allegati)' };
const TITOLO = { o: 'Allegato PTF · scansione del documento', r: 'Allegati rivendita · scansione del documento di rivendita' };

export function fmtBytes(n) {
  if (n == null) return '';
  if (n < 1024 * 1024) return Math.max(1, Math.round(n / 1024)) + ' KB';
  return (n / (1024 * 1024)).toFixed(1).replace('.', ',') + ' MB';
}

const ICON_CLIP = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.6-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9"></path></svg>';
const ICON_PLUS = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"></path></svg>';
const ICON_WARN = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M12 6v8M12 18v.5"></path></svg>';

export class Scansioni {
  constructor(grid) {
    this.g = grid;
    this.input = document.createElement('input');
    this.input.type = 'file';
    this.input.accept = ACCEPT;
    this.input.hidden = true;
    document.body.appendChild(this.input);
    this.input.addEventListener('change', () => {
      const f = this.input.files && this.input.files[0];
      const t = this.target;
      this.input.value = '';
      this.target = null;
      if (f && t) this.upload(t.r, t.k, f);
    });
    this.busy = new Set();
    this.queue = Promise.resolve();   // un caricamento alla volta, nell'ordine scelto
    // un file lasciato fuori dalle celle non deve far aprire il file al browser (pagina persa)
    if (!window.__registroDropGuard) {
      window.__registroDropGuard = true;
      ['dragover', 'drop'].forEach(t => document.addEventListener(t, e => {
        if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files') && !e.defaultPrevented) {
          e.preventDefault();
          if (t === 'dragover') e.dataTransfer.dropEffect = 'none';
        }
      }));
    }
  }

  // ---------------------------------------------------------------- stato
  canUpload() { return this.g.user.role === 'admin' || this.g.user.scansioni !== false; }
  /** Avvisi «manca la scansione»: per chi può caricare, e sempre per l'amministratore (revisore). */
  warn() { return this.canUpload(); }
  hasRiv(r) { return !!(String(r.f.r_cod || '').trim() || String(r.f.r_den || '').trim()); }
  /** Scansioni mancanti della riga, come testo per i messaggi. */
  missing(r) {
    // righe validate o inviate (anche quelle di prima delle scansioni): non più rimediabili
    if (!this.warn() || (r.id == null && !r.dirty) || this.g.locked(r)) return [];
    const out = [];
    if (!r.al.o) out.push(NOME.o);
    if (this.hasRiv(r) && !r.al.r) out.push(NOME.r);
    return out;
  }
  editable(r) { return !this.g.locked(r) && this.canUpload(); }

  // ---------------------------------------------------------------- cella
  cell(k) {
    const td = document.createElement('td');
    td.className = 'ro p-y att';
    const n = document.createElement('span'); n.className = 'att-n';
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'attb';
    b.dataset.f = k === 'o' ? 'all_o' : 'all_r';
    td.append(n, b);
    b.addEventListener('click', () => this.onClick(+b.dataset.i, k));
    // Spazio e clic aprono (comportamento nativo del pulsante); Canc toglie la scansione
    b.addEventListener('keydown', e => {
      if ((e.key === 'Delete' || e.key === 'Backspace') && !e.ctrlKey) { e.preventDefault(); this.remove(+b.dataset.i, k); }
    });
    // trascina il file sulla cella
    td.addEventListener('dragover', e => {
      const i = +b.dataset.i, r = this.g.rows[i];
      if (!r || !this.editable(r) || (k === 'r' && !this.hasRiv(r)) || !e.dataTransfer
        || !Array.from(e.dataTransfer.types || []).includes('Files')) return;
      e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; td.classList.add('drop');
    });
    td.addEventListener('dragleave', () => td.classList.remove('drop'));
    td.addEventListener('drop', e => {
      td.classList.remove('drop');
      const i = +b.dataset.i, r = this.g.rows[i];
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!r || !f || !this.editable(r)) return;
      e.preventDefault();
      b.focus();
      this.upload(r, k, f);
    });
    return td;
  }

  update(r, i) {
    const d = r.dom;
    const p = r.proto;
    ['o', 'r'].forEach(k => {
      const td = k === 'o' ? d.pr : d.pra;
      const b = td.querySelector('.attb');
      const num = td.querySelector('.att-n');
      b.dataset.i = String(i);
      const n = k === 'o' ? p.allp : p.allr;
      num.textContent = p.sent && n != null ? String(n) : '';
      const a = r.al[k];
      const ed = this.editable(r);
      const busy = this.busy.has(r.key + k);
      const needed = k === 'o' || this.hasRiv(r);
      const miss = !a && needed && this.warn() && !this.g.locked(r) && !(r.id == null && isBlank(r));
      let cls = 'attb', html, title;
      if (busy) {
        cls += ' busy'; html = '<span class="spin" aria-hidden="true"></span>'; title = 'Caricamento e compressione in corso…';
      } else if (a) {
        cls += ' has';
        html = ICON_CLIP + (a.pagine > 1 ? '<small>' + a.pagine + '</small>' : '');
        title = 'Scansione: ' + a.nome + ' · ' + a.pagine + (a.pagine === 1 ? ' pagina · ' : ' pagine · ') + fmtBytes(a.bytes)
          + ' (Spazio o clic per vederla' + (ed ? ', sostituirla o toglierla' : '') + ')';
      } else if (ed && needed) {
        cls += miss ? ' miss' : ' add';
        html = miss ? ICON_WARN : ICON_PLUS;
        title = (miss ? 'Manca la scansione ' + NOME[k] + '. ' : '')
          + 'Carica la scansione: clic, Spazio o trascina qui il file (JPG, PNG, HEIC o PDF, max 20 MB). Shift+Ins usa quella della riga sopra.';
      } else {
        cls += ' none'; html = ''; title = needed ? 'Nessuna scansione' : 'Rivendita non compilata';
      }
      b.className = cls;
      if (b.innerHTML !== html) b.innerHTML = html;
      b.title = title;
      b.setAttribute('aria-label', (k === 'o' ? 'Allegato PTF: ' : 'Allegati rivendita: ') + title);
      b.disabled = !a && !(ed && needed);
      b.tabIndex = b.disabled ? -1 : 0;
      td.classList.toggle('miss', miss);
    });
  }

  detail(r, empty) {
    const el = document.getElementById('det-scan');
    if (!el) return;
    const parts = [];
    ['o', 'r'].forEach(k => {
      const a = r.al[k];
      if (a) parts.push((k === 'o' ? 'Scansione: ' : 'Scansione rivendita: ') + a.pagine + (a.pagine === 1 ? ' pagina, ' : ' pagine, ') + fmtBytes(a.bytes)
        + (a.bytes_originale ? ' (file caricato ' + fmtBytes(a.bytes_originale) + ')' : ''));
    });
    const miss = empty ? [] : this.missing(r);
    el.hidden = !parts.length && !miss.length;
    el.className = 'scanline' + (miss.length ? ' miss' : '');
    el.textContent = (miss.length ? 'Manca la scansione ' + miss.join(' e ') + '. ' : '') + parts.join(' · ');
  }

  // ---------------------------------------------------------------- azioni
  onClick(i, k) {
    const r = this.g.rows[i];
    if (!r) return;
    if (r.al[k]) { this.preview(r, k); return; }
    this.pick(r, k);
  }

  pick(r, k) {
    if (!this.editable(r)) return;
    if (k === 'r' && !this.hasRiv(r)) { this.g.setMsg('Compila prima il cliente della rivendita (T, U), poi carica la sua scansione.', 'info'); return; }
    this.target = { r, k };
    this.input.click();
  }

  idx(r) { return this.g.rows.indexOf(r); }

  upload(r, k, file) {
    const key = r.key + k;
    if (this.busy.has(key)) return;
    this.busy.add(key);
    const j = this.idx(r);
    if (j >= 0) this.g.updateRow(j);
    this.queue = this.queue.then(() => this.doUpload(r, k, file)).catch(() => {});
  }

  async doUpload(r, k, file) {
    const key = r.key + k;
    const i = this.idx(r);
    if (i < 0 || !this.editable(r) || (k === 'r' && !this.hasRiv(r))) {
      this.busy.delete(key);
      if (i >= 0) { this.g.updateRow(i); if (k === 'r') this.g.setMsg('Compila prima il cliente della rivendita (T, U), poi carica la sua scansione.', 'info'); }
      return;
    }
    if (file.size > MAX_BYTES || !file.size) {
      this.busy.delete(key); this.g.updateRow(i);
      this.g.setMsg(file.size ? '«' + file.name + '» pesa ' + fmtBytes(file.size) + ': al massimo 20 MB.' : '«' + file.name + '» è vuoto.', 'err');
      return;
    }
    const gen = this.g.loadGen;
    this.g.setMsg('Riga ' + (i + 1) + ': caricamento e compressione di «' + file.name + '» (' + fmtBytes(file.size) + ')…', 'info');
    try {
      const a = await api('POST', '/api/allegati?nome=' + encodeURIComponent(file.name.slice(0, 200)), file);
      if (this.g.loadGen !== gen) return;
      const j = this.idx(r);
      if (j < 0 || this.g.locked(r)) return;
      this.set(r, k, a);
      const pct = a.bytes_originale ? Math.round((1 - a.bytes / a.bytes_originale) * 100) : 0;
      this.g.setMsg('Riga ' + (j + 1) + ': scansione caricata, ' + a.pagine + (a.pagine === 1 ? ' pagina, ' : ' pagine, ') + fmtBytes(a.bytes)
        + (pct > 0 ? ' (file di ' + fmtBytes(a.bytes_originale) + ', −' + pct + '%)' : '') + '.', 'ok');
      // riga completa: si salva subito con il nuovo allegato
      if (r.id != null || Object.keys(this.g.rowErrors(r)).length === 0) this.g.commit(j, false);
    } catch (err) {
      if (err.status === 401) return;
      const j = this.idx(r);
      this.g.setMsg((j >= 0 ? 'Riga ' + (j + 1) + ': ' : '') + 'scansione non caricata. ' + (err instanceof ApiError ? err.message : 'Errore imprevisto') + '.', 'err');
    } finally {
      this.busy.delete(key);
      const j = this.idx(r);
      if (j >= 0) this.g.updateRow(j);
    }
  }

  set(r, k, a) {
    r.al = Object.assign({}, r.al, { [k]: a });
    r.alTolto = Object.assign({}, r.alTolto, { [k]: !a });
    r.dirty = true;
    r.editSeq++;
    delete r.serverErrs[k === 'o' ? 'allegato_id' : 'r_allegato_id'];
    const j = this.idx(r);
    if (j >= 0) { this.g.updateRow(j); this.g.renderCounts(); }
  }

  remove(i, k) {
    const r = this.g.rows[i];
    if (!r || !r.al[k] || !this.editable(r)) return;
    if (!confirm('Togliere la scansione ' + NOME[k] + ' dalla riga ' + (i + 1) + '?')) return;
    this.set(r, k, null);
    this.g.setMsg('Riga ' + (i + 1) + ': scansione tolta. Si salva con la riga (Ctrl+S).', 'info');
    if (r.id != null) this.g.commit(i, false);
  }

  copyFromAbove(i, k) {
    const r = this.g.rows[i];
    if (!r) return;
    if (!this.editable(r)) { this.g.setMsg('La riga ' + (i + 1) + ' è bloccata: non si può modificare.', 'err'); return; }
    if (i === 0) { this.g.setMsg('Non c\'è una riga sopra da cui copiare.', 'err'); return; }
    const src = this.g.rows[i - 1].al[k];
    if (!src) { this.g.setMsg('La riga sopra non ha una scansione da usare.', 'err'); return; }
    if (k === 'r' && !this.hasRiv(r)) { this.g.setMsg('Compila prima il cliente della rivendita, poi usa la sua scansione.', 'info'); return; }
    this.set(r, k, src);
    this.g.setMsg('Riga ' + (i + 1) + ': usa la stessa scansione della riga ' + i + ' (stesso documento, caricata una volta sola).', 'ok');
  }

  /** Righe dello stesso documento: se una ha già la scansione, la riga la condivide. */
  autoShare(i) {
    const r = this.g.rows[i];
    if (!r || !this.editable(r)) return;
    const msg = [];
    const same = (k, x) => (k === 'o'
      ? x.f.o_cod && x.f.o_doc && x.f.o_cod === r.f.o_cod && x.f.o_doc === r.f.o_doc
      : x.f.r_cod && x.f.r_doc && x.f.r_cod === r.f.r_cod && x.f.r_doc === r.f.r_doc);
    ['o', 'r'].forEach(k => {
      if (r.al[k] || r.alTolto[k] || (k === 'r' && !this.hasRiv(r))) return;
      const src = this.g.rows.find(x => x !== r && x.al[k] && same(k, x));
      if (!src) return;
      r.al = Object.assign({}, r.al, { [k]: src.al[k] });
      msg.push('usa la scansione ' + (k === 'o' ? 'del documento ' + r.f.o_doc : 'della rivendita') + ' della riga ' + (this.idx(src) + 1));
    });
    if (msg.length) { r._shared = msg.join(', '); r.editSeq++; }
  }

  /** Cambiato cliente o documento: una scansione presa da un'altra riga (condivisa) non
   *  appartiene più a questa riga e si toglie; quella caricata apposta per la riga resta. */
  onFieldChange(r, f, old) {
    const k = (f === 'o_cod' || f === 'o_doc') ? 'o' : (f === 'r_cod' || f === 'r_doc') ? 'r' : null;
    if (!k || !r.al[k] || old === r.f[f]) return;
    const id = r.al[k].id;
    const sharedWith = this.g.rows.some(x => x !== r && ((x.al.o && x.al.o.id === id) || (x.al.r && x.al.r.id === id)));
    if (!sharedWith) return;
    r.al = Object.assign({}, r.al, { [k]: null });
    const i = this.idx(r);
    this.g.setMsg('Riga ' + (i + 1) + ': cambiato ' + (f.endsWith('cod') ? 'il cliente' : 'il documento')
      + ', quindi non usa più la scansione condivisa con le altre righe. Caricane una per questo documento.', 'info');
  }

  // ---------------------------------------------------------------- anteprima
  async preview(r, k) {
    const a0 = r.al[k];
    if (!a0) return;
    let a = a0;
    try { a = await get('/api/allegati/' + a0.id); } catch (e) { if (e.status === 401) return; }
    const i = this.idx(r);
    const ed = this.editable(r);
    const dlg = document.createElement('dialog');
    dlg.className = 'att-dlg';
    const head = document.createElement('div'); head.className = 'att-h';
    const h = document.createElement('h2');
    h.textContent = TITOLO[k] + (i >= 0 ? ' · riga ' + (i + 1) : '');
    const info = document.createElement('p'); info.className = 'sub';
    const pct = a.bytes_originale ? Math.round((1 - a.bytes / a.bytes_originale) * 100) : 0;
    info.textContent = a.nome + ' · ' + a.pagine + (a.pagine === 1 ? ' pagina' : ' pagine') + ' · ' + fmtBytes(a.bytes)
      + ' salvati nel database cifrato' + (a.bytes_originale ? ' (file caricato ' + fmtBytes(a.bytes_originale) + (pct > 0 ? ', −' + pct + '%' : '') + ')' : '');
    const tools = document.createElement('div'); tools.className = 'tools';
    const btn = (t, cls, fn) => { const b = document.createElement('button'); b.type = 'button'; b.className = 'tb ' + (cls || ''); b.textContent = t; b.addEventListener('click', fn); tools.appendChild(b); return b; };
    if (ed) {
      btn('Sostituisci', '', () => { dlg.close(); this.pick(r, k); });
      btn('Togli', '', () => { dlg.close(); const j = this.idx(r); if (j >= 0) this.remove(j, k); });
    }
    const close = btn('Chiudi', 'primary', () => dlg.close());
    head.append(h, info, tools);
    const pages = document.createElement('div'); pages.className = 'att-pages';
    for (let n = 1; n <= a.pagine; n++) {
      const fig = document.createElement('figure');
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.alt = 'Pagina ' + n + ' di ' + a.pagine;
      img.src = '/api/allegati/' + a.id + '/pagine/' + n + '.jpg';
      const cap = document.createElement('figcaption');
      const pi = a.pagine_info && a.pagine_info[n - 1];
      cap.textContent = 'Pagina ' + n + ' di ' + a.pagine + (pi ? ' · ' + pi.w + '×' + pi.h + ' px · ' + (pi.colore ? 'a colori' : 'scala di grigi') + ' · ' + fmtBytes(pi.bytes) : '');
      fig.append(img, cap);
      pages.appendChild(fig);
    }
    dlg.append(head, pages);
    document.body.appendChild(dlg);
    const back = document.activeElement;
    dlg.addEventListener('close', () => { dlg.remove(); if (back && back.focus) back.focus(); });
    dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });
    dlg.showModal();
    close.focus();
  }
}

function isBlank(r) {
  return Object.keys(r.f).every(k => !String(r.f[k] || '').trim());
}
