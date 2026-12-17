// Griglia di inserimento stile Excel (comportamento del mockup approvato), collegata alle API.
import { get, post, put, ApiError } from './api.js';
import { Scansioni, ATT_KEYS, fmtBytes } from './scansioni.js';
import {
  FIELDS, NUM_FIELDS, LBL, API_TO_GRID, GRID_TO_API, validate, sanitize, isEmpty, isQuietError, isListino,
} from './rules.js';

const $ = id => document.getElementById(id);
const CHIP = {
  nuova: 'Nuova', incompleta: 'Incompleta', nonsalvata: 'Non salvata', salvataggio: 'Salvataggio…',
  da_validare: 'Da validare', da_correggere: 'Da correggere', validata: 'Validata', inviata: 'Inviata',
};
const PREFS_KEY = 'registro.grid.prefs';
// Pannello in basso (scorciatoie + dettagli riga): scelta per utente, nel browser in uso.
const PANEL_KEY = 'registro.grid.panel.u';
const pad = n => String(n).padStart(2, '0');
const hhmm = d => pad(d.getHours()) + ':' + pad(d.getMinutes());
const toComma = v => (v == null ? '' : String(v).replace('.', ','));

function fmtStamp(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d)) return '';
  return pad(d.getDate()) + '/' + pad(d.getMonth() + 1) + '/' + d.getFullYear() + ' ' + hhmm(d);
}
function fmtShortDate(iso) {
  if (!iso) return '';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  return m ? m[3] + '/' + m[2] + '/' + m[1].slice(2) : iso;
}
function isoDaysAgo(n) {
  const d = new Date(); d.setDate(d.getDate() - n);
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
}

let keySeq = 0;

export class Grid {
  constructor({ user, onSaveTime }) {
    this.user = user;
    this.onSaveTime = onSaveTime || (() => {});
    this.rows = [];
    this.active = null;
    this.mode = 'ins';
    this.caus = new Map();      // causali attive (tendina)
    this.causAll = new Map();   // + causali disattivate ancora usate da righe esistenti
    this.body = $('grid-body');
    this.table = $('grid');
    this.prefs = Object.assign({ proto: true, riv: true, note: true, compatta: false }, this.loadPrefs());
    this.panelKey = PANEL_KEY + (user && user.id != null ? user.id : 'x');
    this.panelOn = this.loadPanel();
    this.scan = new Scansioni(this);
    this.bind();
    this.applyPrefs();
    this.applyPanel();
  }

  // ------------------------------------------------------------------ preferenze blocchi
  loadPrefs() { try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch (e) { return {}; } }
  savePrefs() { try { localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs)); } catch (e) { /* ignorato */ } }
  applyPrefs() {
    const p = this.prefs;
    this.table.classList.toggle('no-proto', !p.proto);
    this.table.classList.toggle('no-riv', !p.riv);
    this.table.classList.toggle('no-note', !p.note);
    this.table.classList.toggle('compatta', !!p.compatta);
    document.querySelectorAll('[data-block]').forEach(b => {
      const on = !!p[b.dataset.block];
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', String(on));
    });
    const d = $('btn-dens');
    d.classList.toggle('on', !!p.compatta);
    d.setAttribute('aria-pressed', String(!!p.compatta));
  }

  // ------------------------------------------------------------------ pannello in basso
  loadPanel() { try { return localStorage.getItem(this.panelKey) !== '0'; } catch (e) { return true; } }
  applyPanel() {
    $('view-app').classList.toggle('panel-off', !this.panelOn);
    const b = $('btn-panel');
    $('btn-panel-txt').textContent = this.panelOn ? 'Riduci pannello' : 'Pannello completo';
    b.title = this.panelOn
      ? 'Riduce il pannello in basso a un solo riquadro con la riga corrente, per dare più spazio alla griglia (Alt+P)'
      : 'Riapre il pannello in basso con le scorciatoie da tastiera e i dettagli della riga (Alt+P)';
    $('kbd-card').hidden = !this.panelOn;
  }
  togglePanel() {
    this.panelOn = !this.panelOn;
    this.applyPanel();
    try { localStorage.setItem(this.panelKey, this.panelOn ? '1' : '0'); } catch (e) { /* ignorato */ }
    // la cella in modifica resta visibile anche se la griglia cambia altezza
    const c = document.activeElement;
    if (c && this.body.contains(c) && c.scrollIntoView) c.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  // ------------------------------------------------------------------ eventi
  bind() {
    document.querySelectorAll('[data-block]').forEach(b => b.addEventListener('click', () => {
      this.prefs[b.dataset.block] = !this.prefs[b.dataset.block];
      this.applyPrefs(); this.savePrefs();
    }));
    $('btn-dens').addEventListener('click', () => {
      this.prefs.compatta = !this.prefs.compatta; this.applyPrefs(); this.savePrefs();
    });
    $('btn-panel').addEventListener('click', () => this.togglePanel());
    $('btn-add').addEventListener('click', () => {
      const last = this.rows.length - 1;
      if (last < 0) { this.appendRow(true); return; }
      this.move(last, last + 1, 'o_cod');
    });
    $('btn-dup').addEventListener('click', () => this.copyRow(this.active));
    $('btn-save').addEventListener('click', () => { if (this.active != null) this.commit(this.active, true); });
    $('btn-val').addEventListener('click', () => {
      if (this.active == null) { this.setMsg('Clicca prima una cella della riga da validare.', 'info'); return; }
      this.validateRows([this.active]);
    });
    $('btn-val-all').addEventListener('click', () => {
      const idx = this.rows.map((r, i) => i).filter(i => this.rows[i].status === 'da_validare');
      if (!idx.length) { this.setMsg('Nessuna riga «Da validare» tra quelle mostrate.', 'info'); return; }
      const nl = idx.filter(i => isListino(this.rows[i].f.r_prezzo)).length;
      if (!confirm('Validare ' + idx.length + (idx.length === 1 ? ' riga' : ' righe') + ' «Da validare» mostrate?'
        + (nl ? '\n' + nl + (nl === 1 ? ' riga ha' : ' righe hanno') + ' il prezzo della rivendita «listino»: ' + (nl === 1 ? 'resterà' : 'resteranno') + ' da validare finché non scrivi il prezzo.' : ''))) return;
      this.validateRows(idx);
    });
    $('btn-corr').addEventListener('click', () => { if (this.active != null) this.requestCorrection(this.active, $('corr-note').value); });
    $('corr-note').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('btn-corr').click(); } });

    this.body.addEventListener('input', e => this.onInput(e));
    this.body.addEventListener('change', e => this.onChange(e));
    this.body.addEventListener('focusin', e => this.onFocus(e));
    this.body.addEventListener('keydown', e => this.onKey(e));
    document.addEventListener('keydown', e => {
      // Alt+P: riduce/riapre il pannello in basso (anche mentre si scrive in una cella)
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.code !== 'KeyP' || e.repeat) return;
      if (document.getElementById('page-grid').hidden || document.getElementById('view-app').hidden) return;
      e.preventDefault();
      this.togglePanel();
    });
    document.addEventListener('keydown', e => {
      if (!e.ctrlKey || (e.key !== 's' && e.key !== 'S') || this.body.contains(e.target)) return;
      if (document.getElementById('page-grid').hidden || document.getElementById('view-app').hidden) return;
      e.preventDefault();
      if (this.active != null) this.commit(this.active, true);
    });
    window.addEventListener('beforeunload', e => {
      if (this.leaving) return;
      if (this.rows.some(r => r.dirty && !(r.id == null && isEmpty(r.f)))) { e.preventDefault(); e.returnValue = ''; }
    });
  }

  hasUnsaved() { return this.rows.some(r => r.dirty && !(r.id == null && isEmpty(r.f))); }

  // ------------------------------------------------------------------ dati
  setCausali(list) {
    this.caus = new Map(list.map(c => [String(c.id), c]));
    this.causAll = new Map(this.caus);
  }

  fromApi(a) {
    const f = {};
    FIELDS.forEach(k => { f[k] = ''; });
    Object.keys(a).forEach(k => {
      const g = API_TO_GRID[k] || k;
      if (g in f) f[g] = a[k] == null ? '' : String(a[k]);
    });
    NUM_FIELDS.forEach(k => { f[k] = toComma(f[k]); });
    if (a.causale_id != null && !this.causAll.has(String(a.causale_id))) {
      this.causAll.set(String(a.causale_id), {
        id: a.causale_id, label: a.causale_label || 'Causale ' + a.causale_id,
        value_kind: a.causale_value_kind || 'none', richiede_rivendita: false, inactive: true,
      });
    }
    return {
      key: ++keySeq, id: a.id, status: a.status, row_version: a.row_version, f,
      dirty: false, showErr: false, serverErrs: {}, saving: false, editSeq: 0, pending: false,
      al: { o: a.allegato || null, r: a.r_allegato || null }, alTolto: { o: false, r: false },
      adminNote: a.status === 'da_correggere' ? (a.correction_note || '') : '',
      by: a.created_by ? a.created_by.display_name : '', createdAt: a.created_at, updatedAt: a.updated_at,
      proto: {
        sent: !!a.invio_effettuato, data: a.data_invio, prog: a.invio_prog, sett: a.settimana, mese: a.mese,
        agente: a.agente || '', allp: a.o_allegato_n, allr: a.r_allegati_n,
      },
    };
  }

  blankRow() {
    const f = {};
    FIELDS.forEach(k => { f[k] = ''; });
    return {
      key: ++keySeq, id: null, status: 'bozza', row_version: 0, f, dirty: false, showErr: false,
      al: { o: null, r: null }, alTolto: { o: false, r: false },
      serverErrs: {}, saving: false, editSeq: 0, pending: false, adminNote: '', by: this.user.display_name,
      createdAt: null, updatedAt: null, proto: { sent: false },
    };
  }

  payload(r) {
    const out = {};
    FIELDS.forEach(k => { out[GRID_TO_API[k] || k] = String(r.f[k] || '').trim(); });
    const c = this.causAll.get(String(r.f.caus));
    if (!c || c.value_kind === 'none') out.causale_value = '';
    out.causale_id = r.f.caus ? Number(r.f.caus) : null;
    out.allegato_id = r.al.o ? r.al.o.id : null;
    out.r_allegato_id = r.al.r ? r.al.r.id : null;
    if (r.id != null) out.row_version = r.row_version;
    return out;
  }

  async load(mode, filters) {
    this.loadGen = (this.loadGen || 0) + 1;
    this.mode = mode;
    const mine = this.user.role === 'admin' ? '&created_by=' + this.user.id : '';
    let items = [];
    if (mode === 'ins') {
      // Righe ancora aperte + quelle validate/inviate degli ultimi 30 giorni (contesto, sola lettura)
      const [open, closed] = await Promise.all([
        get('/api/anomalie?status=da_validare,da_correggere&limit=2000' + mine),
        get('/api/anomalie?status=validata,inviata&limit=2000&data_da=' + isoDaysAgo(30) + mine),
      ]);
      items = open.items.concat(closed.items);
    } else if (mode === 'admin') {
      const q = new URLSearchParams({ limit: '2000' });
      if (filters.status) q.set('status', filters.status);
      if (filters.op) q.set('created_by', filters.op);
      if (filters.anno) q.set('anno', filters.anno);
      if (filters.da) q.set('data_da', filters.da);
      if (filters.a) q.set('data_a', filters.a);
      const res = await get('/api/anomalie?' + q.toString());
      items = res.items;
      this.truncated = res.total > res.items.length ? res.total : 0;
    } else {
      const q = new URLSearchParams({ limit: '2000' });
      if (filters.status) q.set('status', filters.status);
      if (filters.anno) q.set('anno', filters.anno);
      if (filters.da) q.set('data_da', filters.da);
      if (filters.a) q.set('data_a', filters.a);
      const res = await get('/api/anomalie?' + q.toString() + mine);
      items = res.items;
      this.truncated = res.total > res.items.length ? res.total : 0;
    }
    items.sort((x, y) => x.id - y.id);
    this.rows = items.map(a => this.fromApi(a));
    if (mode === 'ins') this.rows.push(this.blankRow());
    this.active = null;
    this.renderAll();
    if (mode === 'ins') {
      const i = this.rows.length - 1;
      this.active = i;
      this.updateRow(i);
      this.setMsg('Sei sulla riga ' + (i + 1) + ': compila i campi gialli. Shift+Ins copia il valore dalla riga sopra.', 'info');
      this.focusCell(i, 'o_cod');
    } else {
      const n = this.rows.length;
      this.setMsg(n ? (this.truncated ? 'Mostrate le prime ' + n + ' righe di ' + this.truncated + ': restringi i filtri.' : n + (n === 1 ? ' riga trovata.' : ' righe trovate.'))
        : 'Nessuna riga con questi filtri.', 'info');
      this.renderDetail();
    }
    this.renderCounts();
  }

  // ------------------------------------------------------------------ DOM
  causOptions(r) {
    const opts = ['<option value="">— scegli causale —</option>'];
    const html = s => s.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    this.caus.forEach(c => { opts.push('<option value="' + c.id + '">' + html(c.label) + '</option>'); });
    const cur = r.f.caus;
    if (cur && !this.caus.has(String(cur))) {
      const c = this.causAll.get(String(cur));
      opts.push('<option value="' + html(String(cur)) + '">' + html(c ? c.label : 'Causale ' + cur) + ' (non più in elenco)</option>');
    }
    return opts.join('');
  }

  buildRow(r, i) {
    const tr = document.createElement('tr');
    const inp = (f, cls, attrs) => {
      const td = document.createElement('td');
      const el = document.createElement('input');
      el.className = 'in' + (cls ? ' ' + cls : '');
      el.dataset.f = f;
      Object.entries(attrs || {}).forEach(([k, v]) => el.setAttribute(k, v));
      td.appendChild(el);
      return td;
    };
    const sel = (f, options, label, cls) => {
      const td = document.createElement('td');
      if (cls) td.className = cls;
      const el = document.createElement('select');
      el.className = 'in';
      el.dataset.f = f;
      el.setAttribute('aria-label', label);
      el.innerHTML = options;
      td.appendChild(el);
      return td;
    };
    const ro = (cls, title) => {
      const td = document.createElement('td');
      td.className = 'ro ' + cls;
      if (title) td.title = title;
      return td;
    };
    const UM = '<option value="">—</option><option value="cf">cf</option><option value="kg">kg</option>';

    const n = document.createElement('td'); n.className = 'stk s0 ro'; tr.appendChild(n);
    const st = document.createElement('td'); st.className = 'stk s1';
    const chip = document.createElement('span'); chip.className = 'chip'; st.appendChild(chip); tr.appendChild(st);
    // Protocollo A–G (sola lettura)
    const pa = ro('b-proto p-a'); tr.appendChild(pa);
    const pb = ro('b-proto p-b', 'Valorizzata all\'invio'); tr.appendChild(pb);
    const pc = ro('b-proto p-c'); tr.appendChild(pc);
    const pe = ro('b-proto p-b'); tr.appendChild(pe);
    const pf = ro('b-proto p-b'); tr.appendChild(pf);
    const pg = ro('b-proto p-g', 'Si compilerà dall\'anagrafica agenti (fase successiva)'); tr.appendChild(pg);
    // Origine K–R
    tr.appendChild(inp('o_cod', '', { inputmode: 'numeric', maxlength: '10', 'aria-label': 'Codice cliente', autocomplete: 'off' }));
    tr.appendChild(inp('o_den', 'left', { maxlength: '80', 'aria-label': 'Denominazione cliente', autocomplete: 'off' }));
    tr.appendChild(inp('o_doc', '', { inputmode: 'numeric', maxlength: '12', 'aria-label': 'Documento', autocomplete: 'off' }));
    tr.appendChild(inp('o_data', '', { type: 'date', 'aria-label': 'Data documento', min: '2000-01-01', max: '2100-12-31' }));
    const ctd = document.createElement('td');
    const cdiv = document.createElement('div'); cdiv.className = 'caus';
    const csel = document.createElement('select'); csel.className = 'in'; csel.dataset.f = 'caus';
    csel.setAttribute('aria-label', 'Causale'); csel.innerHTML = this.causOptions(r);
    const cspan = document.createElement('span'); cspan.className = 'cval';
    const cin = document.createElement('input'); cin.className = 'in'; cin.dataset.f = 'cval';
    cin.setAttribute('inputmode', 'decimal'); cin.setAttribute('autocomplete', 'off'); cin.setAttribute('maxlength', '12');
    const cunit = document.createElement('b');
    cspan.append(cin, cunit); cdiv.append(csel, cspan); ctd.appendChild(cdiv); tr.appendChild(ctd);
    tr.appendChild(inp('o_prod', '', { maxlength: '60', 'aria-label': 'Descrizione prodotto', autocomplete: 'off' }));
    tr.appendChild(sel('o_um', UM, 'Unità di misura'));
    tr.appendChild(inp('o_qta', 'right', { inputmode: 'decimal', maxlength: '14', 'aria-label': 'Quantità', autocomplete: 'off' }));
    const pr = this.scan.cell('o'); tr.appendChild(pr);
    const sep = document.createElement('td'); sep.className = 'sep'; tr.appendChild(sep);
    // Rivendita T–AA
    const riv = [
      inp('r_cod', '', { inputmode: 'numeric', maxlength: '10', 'aria-label': 'Codice cliente rivendita', autocomplete: 'off' }),
      inp('r_den', 'left', { maxlength: '80', 'aria-label': 'Denominazione cliente rivendita', autocomplete: 'off' }),
      inp('r_doc', '', { maxlength: '30', 'aria-label': 'Documento rivendita', autocomplete: 'off' }),
      inp('r_data', '', { type: 'date', 'aria-label': 'Data rivendita', min: '2000-01-01', max: '2100-12-31' }),
      sel('r_um', UM, 'Unità di misura rivendita'),
      inp('r_qta', 'right', { inputmode: 'decimal', maxlength: '14', 'aria-label': 'Quantità rivendita', autocomplete: 'off' }),
      // niente tastierino numerico: si può scrivere anche «listino»
      inp('r_prezzo', 'right', { maxlength: '12', placeholder: '0,00', 'aria-label': 'Prezzo rivendita in euro oppure listino', autocomplete: 'off',
        autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false' }),
      inp('r_sconto', 'right', { inputmode: 'decimal', maxlength: '6', placeholder: '%', 'aria-label': 'Sconto rivendita in percentuale', autocomplete: 'off' }),
    ];
    riv.forEach(td => { td.classList.add('b-riv'); tr.appendChild(td); });
    const pra = this.scan.cell('r'); pra.classList.add('b-riv'); tr.appendChild(pra);
    // Note e DDT AC–AE
    const notes = [
      inp('note', 'left note', { maxlength: '200', 'aria-label': 'Altre note', autocomplete: 'off' }),
      inp('ddt_n', '', { maxlength: '30', 'aria-label': 'Numero DDT rivendita', autocomplete: 'off' }),
      sel('ddt_firm', '<option value="">—</option><option value="si">Sì, ricevuta</option><option value="no">Non ancora</option>', 'Copia DDT rivendita firmato'),
    ];
    notes.forEach(td => { td.classList.add('b-note'); tr.appendChild(td); });

    const cells = {};
    tr.querySelectorAll('[data-f]').forEach(el => { cells[el.dataset.f] = el; });
    // i pulsanti degli allegati non sono campi di testo: si aggiornano in scan.update()
    r.dom = { tr, n, chip, pa, pb, pc, pe, pf, pg, pr, pra, cells, cspan, cunit, csel };
    r.causHtml = csel.innerHTML;
    return tr;
  }

  renderAll() {
    this.body.textContent = '';
    if (!this.rows.length) {
      const tr = document.createElement('tr');
      const td = document.createElement('td'); td.colSpan = 30; td.className = 'nodata';
      td.textContent = 'Nessuna riga da mostrare.';
      tr.appendChild(td); this.body.appendChild(tr);
      return;
    }
    const frag = document.createDocumentFragment();
    this.rows.forEach((r, i) => { frag.appendChild(this.buildRow(r, i)); });
    this.body.appendChild(frag);
    this.rows.forEach((r, i) => this.updateRow(i));
  }

  locked(r) {
    // L'amministratore può ancora correggere una riga validata; inviata è in sola lettura per tutti
    if (this.mode === 'admin') return r.status === 'inviata';
    return r.status === 'validata' || r.status === 'inviata';
  }

  rowErrors(r) {
    const errs = validate(r.f, this.causAll);
    if (r.al && r.al.r && !String(r.f.r_cod || '').trim() && !String(r.f.r_den || '').trim()) {
      errs.r_all = 'Allegato della rivendita senza rivendita: compila il cliente della rivendita o togli il file';
    }
    if (r.status === 'validata' && isListino(r.f.r_prezzo) && !errs.r_prezzo) {
      errs.r_prezzo = 'Riga già validata: serve il prezzo in euro, «listino» non è ammesso';
    }
    Object.keys(r.serverErrs).forEach(k => { errs[API_TO_GRID[k] || k] = r.serverErrs[k]; });
    return errs;
  }

  chipKey(r, errs) {
    if (r.saving) return 'salvataggio';
    if (r.id == null) {
      if (isEmpty(r.f)) return 'nuova';
      return r.showErr && Object.keys(errs).length ? 'incompleta' : 'nonsalvata';
    }
    if (r.dirty) return r.showErr && Object.keys(errs).length ? 'incompleta' : 'nonsalvata';
    return r.status;
  }

  updateRow(i) {
    const r = this.rows[i];
    if (!r || !r.dom) return;
    const d = r.dom;
    const lk = this.locked(r);
    const errs = this.rowErrors(r);
    r._errs = errs;
    d.tr.className = (i === this.active ? 'sel' : '') + (lk ? ' lock' : '');
    d.n.textContent = String(i + 1);
    const key = this.chipKey(r, errs);
    r._key = key;
    d.chip.className = 'chip ' + key;
    d.chip.textContent = CHIP[key] || key;
    d.chip.title = r.adminNote || CHIP[key] || key;
    // Protocollo
    const p = r.proto;
    if (p.sent) {
      if (!d.pa.firstChild) d.pa.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C00000" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="Inviata"><path d="M4 12l5 5L20 6"></path></svg>';
    } else d.pa.textContent = '';
    d.pb.textContent = p.sent ? fmtShortDate(p.data) : '';
    d.pc.textContent = p.sent && p.prog != null ? String(p.prog) : '';
    d.pe.textContent = p.sent && p.sett != null ? String(p.sett) : '';
    d.pf.textContent = p.sent && p.mese != null ? String(p.mese) : '';
    d.pg.textContent = p.agente || '—';
    this.scan.update(r, i);
    // Causale
    const html = this.causOptions(r);
    if (html !== r.causHtml) { d.csel.innerHTML = html; r.causHtml = html; }
    const c = this.causAll.get(String(r.f.caus));
    const k = c ? c.value_kind : 'none';
    const showCv = k === 'eur' || k === 'percent';
    d.cspan.classList.toggle('show', showCv);
    d.cunit.textContent = k === 'eur' ? '€' : '%';
    const cv = d.cells.cval;
    cv.placeholder = k === 'eur' ? '0,00' : '0';
    cv.setAttribute('aria-label', k === 'eur' ? 'Importo in euro della causale' : 'Percentuale di sconto della causale');
    d.cells.o_qta.placeholder = r.f.o_um === 'cf' ? 'intero' : (r.f.o_um === 'kg' ? '0,000' : '');
    d.cells.r_qta.placeholder = r.f.r_um === 'cf' ? 'intero' : (r.f.r_um === 'kg' ? '0,000' : '');
    // Valori, errori, blocco
    const fromServer = new Set(Object.keys(r.serverErrs).map(k => API_TO_GRID[k] || k));
    FIELDS.forEach(f => {
      const el = d.cells[f];
      if (!el) return;
      el.dataset.i = String(i);
      const v = r.f[f] == null ? '' : r.f[f];
      if (el.value !== v) el.value = v;
      el.disabled = lk;
      const m = errs[f];
      const show = !!m && (r.showErr || fromServer.has(f) || !isQuietError(m));
      el.classList.toggle('err', show);
      el.title = show ? m : '';
      if (f === 'r_prezzo') {
        const lis = !show && isListino(v);
        el.classList.toggle('lis', lis);
        if (lis) el.title = this.mode === 'admin'
          ? 'Prezzo «listino»: scrivi il prezzo in euro, salva (Ctrl+S) e poi valida'
          : 'Prezzo «listino»: il validatore scriverà il prezzo in euro';
      }
    });
    if (i === this.active) this.renderDetail();
  }

  renderCounts() {
    let val = 0, cor = 0, inc = 0;
    this.rows.forEach(r => {
      const k = r._key || this.chipKey(r, this.rowErrors(r));
      if (k === 'da_validare') val++;
      if (k === 'da_correggere') cor++;
      if (k === 'incompleta') inc++;
    });
    $('c-tot').textContent = String(this.rows.filter(r => !(r.id == null && isEmpty(r.f))).length);
    $('c-val').textContent = String(val);
    $('c-cor').textContent = String(cor);
    $('c-inc').textContent = String(inc);
    const lis = this.rows.filter(r => r.id != null && !this.locked(r) && isListino(r.f.r_prezzo)).length;
    $('c-lis').textContent = String(lis);
    $('c-lis-w').hidden = !lis;
    const senza = this.rows.filter(r => r.id != null && this.scan.missing(r).length).length;
    $('c-scan').textContent = String(senza);
    $('c-scan-w').hidden = !this.scan.warn();
  }

  renderDetail() {
    const r = this.active != null ? this.rows[this.active] : null;
    const chip = $('det-chip'), note = $('det-note'), errsEl = $('det-errs'), ok = $('det-ok');
    if (!r) {
      if ($('det-adm')) $('det-adm').hidden = true;
      $('det-h').textContent = 'Nessuna riga selezionata';
      $('det-meta').textContent = 'Clicca una cella della griglia.';
      $('det-meta').title = '';
      chip.hidden = true; note.hidden = true; errsEl.hidden = true; ok.hidden = true;
      return;
    }
    const i = this.active;
    const adm = $('det-adm');
    if (adm) adm.hidden = !(this.mode === 'admin' && r.id != null && r.status !== 'inviata');
    $('det-h').textContent = 'Riga ' + (i + 1) + (r.f.o_den ? ' · ' + r.f.o_den : '');
    let meta;
    if (r.id == null) meta = 'Nuova riga di ' + (r.by || 'te') + ', non ancora salvata.';
    else {
      meta = 'Inserita da ' + (r.by || '—') + (r.createdAt ? ' il ' + fmtStamp(r.createdAt) : '');
      if (r.updatedAt && r.updatedAt !== r.createdAt) meta += ' · ultimo salvataggio ' + fmtStamp(r.updatedAt);
      if (r.proto.sent) meta += ' · inviata con prog. ' + r.proto.prog + ' del ' + fmtShortDate(r.proto.data);
    }
    $('det-meta').textContent = meta;
    $('det-meta').title = meta;
    const key = r._key || 'nuova';
    chip.hidden = false; chip.className = 'chip ' + key; chip.textContent = CHIP[key] || key;
    note.hidden = !r.adminNote;
    $('det-note-text').textContent = r.adminNote || '';
    const empty = r.id == null && isEmpty(r.f);
    this.scan.detail(r, empty);
    const lisEl = $('det-lis');
    lisEl.hidden = !isListino(r.f.r_prezzo) || this.locked(r);
    lisEl.textContent = this.mode === 'admin'
      ? 'Prezzo della rivendita «listino»: per validare la riga scrivi il prezzo in euro nella colonna Prezzo (Y) e salva.'
      : 'Prezzo della rivendita «listino»: la riga si salva, il validatore scriverà il prezzo in euro prima dell\'invio.';
    const list = Object.keys(r._errs || {});
    errsEl.textContent = '';
    if (list.length && !empty) {
      list.forEach(f => {
        const li = document.createElement('li');
        const b = document.createElement('strong'); b.textContent = LBL[f] || f;
        li.append(b, ': ' + r._errs[f]);
        errsEl.appendChild(li);
      });
      errsEl.hidden = false; ok.hidden = true;
    } else {
      errsEl.hidden = true; ok.hidden = false;
      ok.textContent = empty ? 'Riga vuota: inizia dal Codice Cliente, oppure premi Ctrl+Shift+Ins per copiare la riga sopra.'
        : this.locked(r) ? 'Riga ' + (r.proto.sent || r.status === 'inviata' ? 'inviata' : 'validata dall\'amministratore') + ': in sola lettura.'
          : 'Tutti i campi obbligatori sono a posto.';
    }
    // in Validazione una riga «listino» non è «a posto»: basta l'avviso arancione
    if (this.mode === 'admin' && !lisEl.hidden) ok.hidden = true;
  }

  setMsg(text, tone) {
    const m = $('msg');
    m.className = 'msg' + (tone === 'err' ? ' err' : tone === 'ok' ? ' ok' : '');
    $('msg-text').textContent = text;
  }

  focusCell(i, f) {
    const r = this.rows[i];
    if (!r || !r.dom) return;
    let el = r.dom.cells[f];
    if (!el || el.disabled || el.offsetParent === null) el = r.dom.cells.o_cod;
    if (el && !el.disabled) { el.focus(); if (el.select && el.type !== 'date' && el.tagName === 'INPUT') el.select(); }
  }

  // ------------------------------------------------------------------ modifica
  setField(i, f, v, msg) {
    const r = this.rows[i];
    if (!r || this.locked(r)) return;
    const prevKind = (this.causAll.get(String(r.f.caus)) || {}).value_kind;
    const old = r.f[f];
    r.f[f] = v;
    r.dirty = true;
    r.editSeq++;
    this.scan.onFieldChange(r, f, old);
    if (r.serverErrs[GRID_TO_API[f] || f]) delete r.serverErrs[GRID_TO_API[f] || f];
    if (f === 'caus') {
      const c = this.causAll.get(String(v));
      const nk = c ? c.value_kind : undefined;
      if (prevKind !== nk) r.f.cval = '';
      delete r.serverErrs.causale_value;
      if (c && c.richiede_rivendita) {
        if (!msg) msg = 'Causale «' + c.label + '»: nella rivendita sono obbligatori Codice Cliente, Denominazione, U.M., Quantità e Prezzo.';
        if (!this.prefs.riv) { this.prefs.riv = true; this.applyPrefs(); this.savePrefs(); }
      }
      if (nk === 'eur' || nk === 'percent') {
        if (!msg) msg = 'Causale «' + c.label + '»: inserisci ' + (nk === 'eur' ? 'l\'importo in euro' : 'la percentuale di sconto') + ' nel campo accanto (obbligatorio).';
        this.updateRow(i);
        setTimeout(() => this.focusCell(i, 'cval'), 0);
      }
    }
    if (msg) this.setMsg(msg, 'info');
    this.updateRow(i);
    this.renderCounts();
  }

  onInput(e) {
    const el = e.target;
    if (el.tagName !== 'INPUT' || el.type === 'date') return;
    const f = el.dataset.f, i = +el.dataset.i;
    const r = this.rows[i];
    if (!r || this.locked(r)) return;
    const s = sanitize(f, el.value, r.f);
    if (s && s.rej) {
      const pos = Math.max(0, (el.selectionStart || 1) - 1);
      el.value = r.f[f];
      try { el.setSelectionRange(pos, pos); } catch (err) { /* ignorato */ }
      this.setMsg(s.rej + '.', 'err');
      return;
    }
    this.setField(i, f, s);
  }

  onChange(e) {
    const el = e.target;
    if (el.tagName === 'INPUT' && el.type !== 'date') return; // già gestito da input
    const f = el.dataset.f, i = +el.dataset.i;
    if (!f) return;
    this.setField(i, f, el.value);
  }

  onFocus(e) {
    const el = e.target;
    if (!el.dataset || el.dataset.i === undefined) return;
    const i = +el.dataset.i;
    const prev = this.active;
    if (prev === i) return;
    this.active = i;
    if (prev != null && this.rows[prev]) this.updateRow(prev);
    this.updateRow(i);
    let committing = false;
    if (prev != null && prev !== i) committing = this.commit(prev, false);
    if (!committing) {
      const r = this.rows[i];
      this.setMsg(this.locked(r) ? 'Riga ' + (i + 1) + ': ' + (r.status === 'inviata' ? 'inviata' : 'validata') + ', in sola lettura.'
        : 'Riga ' + (i + 1) + ': Shift+Ins copia il valore della cella sopra, Ctrl+Shift+Ins l\'intera riga.', 'info');
    }
  }

  onKey(e) {
    const el = e.target;
    const f = el.dataset && el.dataset.f;
    if (!f) return;
    const i = +el.dataset.i;
    const isIns = e.key === 'Insert';
    if (isIns && e.shiftKey && e.ctrlKey) { e.preventDefault(); this.copyRow(i); return; }
    if ((isIns && e.shiftKey) || (e.ctrlKey && e.key === '\'')) {
      e.preventDefault();
      if (ATT_KEYS[f]) this.scan.copyFromAbove(i, ATT_KEYS[f]); else this.copyCell(i, f, el);
      return;
    }
    if (e.ctrlKey && (e.key === 's' || e.key === 'S')) { e.preventDefault(); this.commit(i, true); return; }
    const nav = el.tagName !== 'SELECT' && el.type !== 'date';
    if (e.key === 'Enter' || (nav && e.key === 'ArrowDown')) { e.preventDefault(); this.move(i, i + 1, f); return; }
    if (nav && e.key === 'ArrowUp') { e.preventDefault(); this.move(i, i - 1, f); }
  }

  copyCell(i, f, el) {
    const r = this.rows[i];
    if (this.locked(r)) { this.setMsg('La riga ' + (i + 1) + ' è bloccata: non si può modificare.', 'err'); return; }
    if (i === 0) { this.setMsg('Non c\'è una riga sopra da cui copiare.', 'err'); return; }
    const src = this.rows[i - 1];
    let v = src.f[f];
    if (!String(v || '').trim()) { this.setMsg('La cella della riga sopra è vuota: niente da copiare.', 'err'); return; }
    if (f === 'caus' && !this.caus.has(String(v))) { this.setMsg('La causale della riga sopra non è più in elenco.', 'err'); return; }
    if (el) { el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 500); }
    const shown = f === 'caus' ? this.caus.get(String(v)).label : v;
    if (f === 'caus') {
      // la causale porta con sé il suo valore, se ce l'ha
      this.setField(i, 'caus', v, 'Copiato «' + shown + '» dalla riga ' + i + ' (Shift+Ins).');
      if (src.f.cval) this.setField(i, 'cval', src.f.cval);
      setTimeout(() => this.focusCell(i, 'caus'), 0);
      return;
    }
    this.setField(i, f, v, 'Copiato «' + shown + '» dalla riga ' + i + ' (Shift+Ins).');
    if (el && el.tagName === 'INPUT' && el.type !== 'date') el.select();
  }

  copyRow(i) {
    if (i == null || i === 0) { this.setMsg('Non c\'è una riga sopra da copiare.', 'err'); return; }
    const r = this.rows[i];
    if (!r) return;
    if (this.locked(r)) { this.setMsg('La riga ' + (i + 1) + ' è bloccata: non si può modificare.', 'err'); return; }
    const src = this.rows[i - 1];
    FIELDS.forEach(f => { r.f[f] = src.f[f]; });
    if (src.f.caus && !this.caus.has(String(src.f.caus))) { r.f.caus = ''; r.f.cval = ''; }
    // la scansione non si copia qui: al salvataggio la riga usa quella di una riga con lo stesso
    // documento (vedi scan.autoShare), così cambiando il numero di documento non resta quella sbagliata
    r.al = { o: null, r: null }; r.alTolto = { o: false, r: false };
    r.dirty = true; r.editSeq++; r.serverErrs = {};
    this.updateRow(i);
    this.renderCounts();
    this.setMsg('Copiata la riga ' + i + ' nella riga ' + (i + 1) + ': cambia ora prodotto e quantità.', 'info');
    this.focusCell(i, 'o_prod');
  }

  appendRow(focus) {
    const r = this.blankRow();
    this.rows.push(r);
    if (this.rows.length === 1) this.body.textContent = '';
    const i = this.rows.length - 1;
    this.body.appendChild(this.buildRow(r, i));
    this.updateRow(i);
    this.renderCounts();
    if (focus) this.focusCell(i, 'o_cod');
    return i;
  }

  move(i, j, f) {
    const rows = this.rows;
    if (j < 0) return;
    if (j >= rows.length) {
      if (this.mode !== 'ins') return;
      const r = rows[i];
      if (r && !this.locked(r)) {
        if (r.id == null && isEmpty(r.f)) {
          this.setMsg('La riga ' + (i + 1) + ' è ancora vuota: compilala prima di aprirne un\'altra.', 'info');
          this.focusCell(i, 'o_cod');
          return;
        }
        const errs = this.rowErrors(r);
        if ((r.dirty || r.id == null) && Object.keys(errs).length) {
          this.commit(i, true); // mostra gli errori
          return;
        }
      }
      // La riga corrente si salva quando il fuoco passa alla nuova (focusin)
      this.appendRow(true);
      return;
    }
    let k = j; const dir = j > i ? 1 : -1;
    while (k >= 0 && k < rows.length && this.locked(rows[k])) k += dir;
    if (k < 0 || k >= rows.length) {
      if (dir > 0 && this.mode === 'ins') { this.move(i, rows.length, f); return; }
      this.setMsg('Le righe ' + (dir < 0 ? 'sopra' : 'sotto') + ' sono già validate o inviate: non modificabili.', 'info');
      return;
    }
    this.focusCell(k, f);
  }

  // ------------------------------------------------------------------ amministratore
  async validateRows(indexes) {
    const all = indexes.map(i => this.rows[i]).filter(r => r && r.id != null && (r.status === 'da_validare' || r.status === 'da_correggere'));
    // prezzo «listino»: il validatore deve prima scrivere il prezzo in euro (sulle righe salvate)
    const lis = all.filter(r => isListino(r.f.r_prezzo) && !r.dirty && !r.saving);
    const list = all.filter(r => !lis.includes(r));
    const nums = rs => rs.map(r => this.rows.indexOf(r) + 1).join(', ');
    const lisMsg = lis.length ? (lis.length === 1 ? 'Riga ' + nums(lis) + ' non validata' : 'Righe ' + nums(lis) + ' non validate')
      + ': prezzo della rivendita «listino». Scrivi il prezzo in euro nella colonna Prezzo (Y), salva e poi valida.' : '';
    if (!list.length) { this.setMsg(lisMsg || 'Nessuna riga da validare tra quelle scelte.', lisMsg ? 'err' : 'info'); return; }
    const dirty = list.filter(r => r.dirty || r.saving);
    if (dirty.length) {
      this.setMsg('Prima salva le modifiche (Ctrl+S) delle righe ' + dirty.map(r => this.rows.indexOf(r) + 1).join(', ') + ', poi validale.', 'err');
      return;
    }
    const gen = this.loadGen;
    try {
      const res = await post('/api/admin/anomalie/validate', { items: list.map(r => ({ id: r.id, row_version: r.row_version })) });
      if (this.loadGen !== gen) return;
      const byId = new Map(res.items.map(a => [a.id, a]));
      list.forEach(r => {
        const a = byId.get(r.id);
        if (!a) return;
        const fresh = this.fromApi(a);
        Object.assign(r, { status: fresh.status, row_version: fresh.row_version, adminNote: '', updatedAt: fresh.updatedAt });
        const j = this.rows.indexOf(r);
        if (j >= 0) this.updateRow(j);
      });
      this.renderCounts();
      const done = list.length === 1 ? 'Riga ' + (this.rows.indexOf(list[0]) + 1) + ' validata: pronta per l\'invio.'
        : list.length + ' righe validate: pronte per l\'invio.';
      this.setMsg(lisMsg ? done + ' ' + lisMsg : done, lisMsg ? 'err' : 'ok');
    } catch (err) {
      if (err.status === 401) return;
      const rows = err.detail && err.detail.rows ? Object.keys(err.detail.rows).map(id => {
        const r = this.rows.find(x => String(x.id) === id);
        return (r ? 'riga ' + (this.rows.indexOf(r) + 1) : 'id ' + id) + ' (' + err.detail.rows[id] + ')';
      }).join(', ') : '';
      this.setMsg(err.message + (rows ? ': ' + rows : '') + '. Premi «Ricarica» per i dati aggiornati.', 'err');
    }
  }

  async requestCorrection(i, note) {
    const r = this.rows[i];
    if (!r || r.id == null) return;
    note = (note || '').trim();
    if (!note) { this.setMsg('Scrivi la nota per l\'operatore: spiega cosa correggere.', 'err'); $('corr-note').focus(); return; }
    if (r.dirty || r.saving) { this.setMsg('Prima salva le modifiche della riga (Ctrl+S), poi rimandala in correzione.', 'err'); return; }
    const gen = this.loadGen;
    try {
      const a = await post('/api/admin/anomalie/' + r.id + '/request-correction', { note, row_version: r.row_version });
      if (this.loadGen !== gen) return;
      const fresh = this.fromApi(a);
      Object.assign(r, { status: fresh.status, row_version: fresh.row_version, adminNote: fresh.adminNote, updatedAt: fresh.updatedAt });
      const j = this.rows.indexOf(r);
      if (j >= 0) { this.updateRow(j); this.renderCounts(); }
      $('corr-note').value = '';
      this.setMsg('Riga ' + (j + 1) + ' rimandata a ' + (r.by || 'l\'operatore') + ' con la nota.', 'ok');
    } catch (err) {
      if (err.status === 401) return;
      this.setMsg('Correzione non richiesta: ' + err.message, 'err');
    }
  }

  // ------------------------------------------------------------------ salvataggio
  /** Salva la riga i se completa. Restituisce true se ha mostrato un messaggio (errore o salvataggio). */
  commit(i, explicit) {
    const r = this.rows[i];
    if (!r || this.locked(r)) return false;
    if (r.id == null && isEmpty(r.f)) {
      if (explicit) this.setMsg('La riga ' + (i + 1) + ' è vuota: niente da salvare.', 'info');
      return explicit;
    }
    if (!r.dirty && r.id != null) {
      if (explicit) this.setMsg('Riga ' + (i + 1) + ': nessuna modifica da salvare.', 'info');
      return explicit;
    }
    if (r.saving) { r.pending = true; return true; }
    this.scan.autoShare(i);
    const errs = validate(r.f, this.causAll);
    const rAll = this.rowErrors(r).r_all;
    if (rAll) errs.r_all = rAll;
    if (r.status === 'validata' && isListino(r.f.r_prezzo) && !errs.r_prezzo) {
      errs.r_prezzo = 'Riga già validata: serve il prezzo in euro, «listino» non è ammesso';
    }
    const n = Object.keys(errs).length;
    if (n) {
      r.showErr = true;
      this.updateRow(i); this.renderCounts();
      this.setMsg('Riga ' + (i + 1) + ' non salvata: ' + n + (n === 1 ? ' campo da sistemare' : ' campi da sistemare') + ' (in rosso). Nessuna riga parziale viene registrata.', 'err');
      return true;
    }
    this.save(i);
    return true;
  }

  async save(i) {
    const r = this.rows[i];
    const seq = r.editSeq;
    const gen = this.loadGen;
    const wasCorr = r.status === 'da_correggere';
    // indice attuale della riga: la griglia può essere stata ricaricata durante il salvataggio
    const idx = () => (this.loadGen === gen ? this.rows.indexOf(r) : -1);
    r.saving = true;
    this.updateRow(i);
    try {
      const body = this.payload(r);
      const res = r.id == null ? await post('/api/anomalie', body) : await put('/api/anomalie/' + r.id, body);
      const fresh = this.fromApi(res);
      r.id = fresh.id; r.status = fresh.status; r.row_version = fresh.row_version;
      r.adminNote = fresh.adminNote; r.by = fresh.by; r.createdAt = fresh.createdAt; r.updatedAt = fresh.updatedAt;
      r.proto = fresh.proto;
      r.serverErrs = {};
      if (r.editSeq === seq) { r.f = fresh.f; r.al = fresh.al; r.dirty = false; r.showErr = false; }
      const t = hhmm(new Date());
      this.onSaveTime(t);
      const j = idx();
      if (j >= 0) {
        const miss = this.scan.missing(r);
        this.setMsg('Riga ' + (j + 1) + (wasCorr ? ' corretta e rimandata all\'amministratore' : ' salvata alle ' + t + ' · in attesa di validazione')
          + (r._shared ? ' · ' + r._shared : '')
          + (miss.length ? ' · Attenzione: manca la scansione ' + miss.join(' e ') + '.' : '.'), miss.length ? 'info' : 'ok');
        r._shared = '';
      }
    } catch (err) {
      r.pending = false;
      await this.handleSaveError(r, err, idx);
    } finally {
      r.saving = false;
      const j = idx();
      if (j >= 0) {
        this.updateRow(j);
        this.renderCounts();
        if (r.pending) { r.pending = false; if (r.dirty) this.commit(j, false); }
      }
      r.pending = false;
    }
  }

  async handleSaveError(r, err, idx) {
    const n = () => { const j = idx(); return j >= 0 ? 'Riga ' + (j + 1) : 'Una riga'; };
    if (!(err instanceof ApiError)) { if (idx() >= 0) this.setMsg(n() + ' non salvata: errore imprevisto.', 'err'); return; }
    if (err.status === 422 && err.errors) {
      r.serverErrs = Object.assign({}, err.errors);
      r.showErr = true;
      if (idx() >= 0) this.setMsg(n() + ' non salvata: ' + err.message, 'err');
      return;
    }
    if (err.status === 409) {
      let fresh = err.detail && err.detail.current ? this.fromApi(err.detail.current) : null;
      if (!fresh && r.id != null) {
        try { fresh = this.fromApi(await get('/api/anomalie/' + r.id)); } catch (e) { fresh = null; }
      }
      if (idx() < 0) return;
      if (!fresh) { this.setMsg(n() + ' non salvata: ' + err.message, 'err'); return; }
      Object.assign(r, { status: fresh.status, row_version: fresh.row_version, adminNote: fresh.adminNote,
        proto: fresh.proto, updatedAt: fresh.updatedAt });
      if (this.locked(r)) {
        // ormai validata o inviata: valgono i dati del server
        Object.assign(r, { f: fresh.f, al: fresh.al, dirty: false, showErr: false, serverErrs: {} });
        this.setMsg(n() + ' non salvata: nel frattempo è stata ' + (r.status === 'inviata' ? 'inviata' : 'validata') + ' dall\'amministratore. Ora mostra i dati registrati.', 'err');
        return;
      }
      // le modifiche restano sullo schermo: basta salvare di nuovo sulla versione aggiornata
      const diff = FIELDS.filter(f => (fresh.f[f] || '') !== (r.f[f] || '')).map(f => LBL[f] || f);
      ['o', 'r'].forEach(k => {
        const a = (fresh.al[k] || {}).id, b = (r.al[k] || {}).id;
        if (a !== b) diff.push(k === 'o' ? 'scansione Allegato PTF' : 'scansione della rivendita');
      });
      this.setMsg(n() + ' non salvata: era stata modificata sul server' + (r.adminNote ? ' (c\'è una nota dell\'amministratore)' : '')
        + '. Le tue modifiche sono ancora sullo schermo' + (diff.length ? ' (diverse dal server: ' + diff.join(', ') + ')' : '')
        + ': premi Ctrl+S per salvarle.', 'err');
      return;
    }
    if (idx() < 0) return;
    if (err.status === 401) { this.setMsg('Sessione scaduta: accedi di nuovo. ' + n() + ' non è stata salvata.', 'err'); return; }
    if (err.status === 0) {
      this.setMsg(n() + ': ' + err.message + '. Se la connessione è caduta durante il salvataggio, controlla in «Le mie anomalie» prima di salvarla di nuovo, per non creare un doppione.', 'err');
      return;
    }
    this.setMsg(n() + ' non salvata: ' + err.message, 'err');
  }
}
