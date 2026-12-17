// Pagine dell'amministratore: «Invii ed export» e «Amministrazione» (utenti, causali, email).
// Tutto il DOM è costruito con textContent: nessun dato del server finisce in innerHTML.
import { get, post, put, ApiError } from './api.js';

const MESI = ['gen', 'feb', 'mar', 'apr', 'mag', 'giu', 'lug', 'ago', 'set', 'ott', 'nov', 'dic'];
const KIND = { none: 'Nessun valore', eur: 'Importo €', percent: 'Percentuale %' };

// ------------------------------------------------------------------ piccoli aiuti DOM
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'text') el.textContent = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, String(v));
  }
  kids.flat().forEach(c => { if (c != null && c !== false) el.append(c instanceof Node ? c : String(c)); });
  return el;
}
const fmtDate = iso => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || ''); return m ? m[3] + '/' + m[2] + '/' + m[1] : ''; };
function fmtStamp(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d)) return '—';
  const p = n => String(n).padStart(2, '0');
  return p(d.getDate()) + '/' + p(d.getMonth() + 1) + '/' + d.getFullYear() + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}
function field(label, input, hint) {
  const id = input.id || ('f' + Math.random().toString(36).slice(2, 9));
  input.id = id;
  return h('div', { class: 'field' }, h('label', { for: id, text: label }), input, hint ? h('span', { class: 'hint', text: hint }) : null);
}
function msgBox() {
  const el = h('div', { class: 'form-msg', role: 'status', hidden: true });
  el.show = (text, ok) => { el.hidden = !text; el.textContent = text || ''; el.classList.toggle('ok', !!ok); };
  return el;
}
function errText(err) { return err instanceof ApiError ? err.message : String(err && err.message || err); }
function markErrors(form, errors) {
  form.querySelectorAll('.err').forEach(e => e.classList.remove('err'));
  Object.keys(errors || {}).forEach(k => { const el = form.querySelector('[name="' + k + '"]'); if (el) el.classList.add('err'); });
}
function tempPassword() {
  // 14 caratteri leggibili (niente 0/O, 1/l/I), con almeno un trattino
  const a = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  const buf = new Uint32Array(12);
  crypto.getRandomValues(buf);
  const s = Array.from(buf, n => a[n % a.length]).join('');
  return s.slice(0, 6) + '-' + s.slice(6);
}

let ctx = null;

export async function open(root, page, context) {
  ctx = context;
  root.textContent = '';
  root.append(h('p', { class: 'loading', text: 'Caricamento…' }));
  try {
    const content = page === 'invii' ? await pageInvii() : await pageAdmin();
    root.textContent = '';
    root.append(content);
  } catch (err) {
    if (err.status === 401) return;
    root.textContent = '';
    root.append(h('div', { class: 'form-msg', text: 'Caricamento non riuscito: ' + errText(err) }));
  }
}

function reopen(page) { open(document.getElementById('page-admin'), page, ctx); }

// ================================================================== INVII ED EXPORT
async function pageInvii() {
  const data = await get('/api/admin/invii');
  const msg = msgBox();
  const n = data.pending.length;

  // --- nuovo invio
  const prog = h('input', { type: 'number', min: 1, max: 999999, value: data.next_prog, name: 'prog', inputmode: 'numeric' });
  const sendBtn = h('button', { type: 'button', class: 'tb primary', disabled: !n || !data.smtp_ready }, 'Invia ora');
  const prevBtn = h('a', { class: 'tb', href: '#', role: 'button' }, 'Anteprima PDF');
  const setPrev = () => { prevBtn.href = '/api/admin/invii/anteprima.pdf?prog=' + encodeURIComponent(prog.value || data.next_prog); };
  setPrev();
  prog.addEventListener('input', setPrev);
  prevBtn.target = '_blank';
  prevBtn.rel = 'noopener';
  if (!n) { prevBtn.setAttribute('aria-disabled', 'true'); prevBtn.classList.add('off'); prevBtn.addEventListener('click', e => e.preventDefault()); }
  const sc = data.pending_scansioni || { n: 0, bytes: 0, righe_senza: [], rivendite_senza: [] };
  const scanBtn = h('a', { class: 'tb', href: '#', target: '_blank', rel: 'noopener' }, 'Anteprima scansioni');
  const setScan = () => { scanBtn.href = '/api/admin/invii/anteprima-scansioni.pdf?prog=' + encodeURIComponent(prog.value || data.next_prog); };
  setScan();
  prog.addEventListener('input', setScan);
  if (!sc.n) { scanBtn.setAttribute('aria-disabled', 'true'); scanBtn.classList.add('off'); scanBtn.addEventListener('click', e => e.preventDefault()); }
  const mb = b => (b / (1024 * 1024)).toFixed(1).replace('.', ',') + ' MB';
  const senza = sc.righe_senza.length, rivSenza = sc.rivendite_senza.length;
  const scanInfo = n ? h('p', { class: 'sub' },
    'Scansioni: ' + sc.n + (sc.n === 1 ? ' file, ' : ' file, ') + mb(sc.bytes) + ' (secondo allegato dell\'email, stesso ordine delle righe).',
    senza || rivSenza ? h('span', { class: 'warn-inline', text: ' Senza scansione: ' + senza + (senza === 1 ? ' riga' : ' righe')
      + (rivSenza ? ', ' + rivSenza + (rivSenza === 1 ? ' rivendita' : ' rivendite') : '') + ' (le vedi in Validazione).' }) : null,
    sc.bytes > (data.email_max_raw_bytes || data.email_max_bytes) * 0.9 ? h('span', { class: 'warn-inline', text: ' Attenzione: le scansioni sono vicine al limite dell\'email (' + mb(data.email_max_bytes) + ' dopo la codifica): oltre, l\'invio non parte e va fatto in due volte.' }) : null) : null;

  sendBtn.addEventListener('click', async () => {
    const p = parseInt(prog.value, 10);
    if (!(p >= 1)) { msg.show('Indica un numero di «Invio prog.» valido.'); prog.focus(); return; }
    if (!confirm('Inviare ' + n + (n === 1 ? ' riga' : ' righe') + ' con «Invio prog.» ' + p + ' a:\n' + data.recipients.join(', ') + '?')) return;
    sendBtn.disabled = true;
    msg.show('Invio in corso…', true);
    try {
      const res = await post('/api/admin/invii', { items: data.pending, prog: p });
      reopen('invii');
      setTimeout(() => flash('Invio prog. ' + res.prog + ' eseguito: ' + res.righe + ' righe inviate a ' + res.recipients.join(', ') + '.'
        + (res.rifiutati.length ? ' Attenzione: il server ha rifiutato ' + res.rifiutati.join(', ') + '.' : ''), res.rifiutati.length > 0), 50);
    } catch (err) {
      msg.show(errText(err));
      sendBtn.disabled = false;
    }
  });

  const newCard = h('section', { class: 'card' },
    h('h2', { text: 'Nuovo invio a FILENI' }),
    h('p', { class: 'sub' }, 'Righe validate non ancora inviate: ', h('span', { class: 'big', text: String(n) })),
    data.listino_da_prezzare ? h('p', { class: 'sub' }, h('span', { class: 'warn-inline', text: data.listino_da_prezzare
      + (data.listino_da_prezzare === 1 ? ' riga da validare ha' : ' righe da validare hanno')
      + ' il prezzo della rivendita «listino»: non partono finché in Validazione non scrivi il prezzo in euro e le validi.' })) : null,
    !data.smtp_ready ? h('div', { class: 'warn' }, 'Email non configurata: completa server, mittente e destinatari in ',
      h('a', { href: '#admin' }, 'Amministrazione › Email'), '.') : null,
    data.smtp_ready ? h('p', { class: 'sub', text: 'Destinatari: ' + data.recipients.join(', ') }) : null,
    h('div', { class: 'row-form' },
      field('Invio prog.', prog, 'Proposto il successivo del ' + data.anno + '; puoi cambiarlo.'),
      h('div', { class: 'tools' }, prevBtn, scanBtn, sendBtn)),
    scanInfo,
    h('p', { class: 'sub', text: 'All\'invio il sistema assegna Invio prog., data, settimana, mese e i numeri degli allegati; '
      + 'se l\'email non parte nessuna riga viene segnata come inviata.' }),
    msg);

  // --- elenco invii
  const rows = data.items.map(inv => {
    const again = h('button', { type: 'button', class: 'tb sm' }, 'Invia di nuovo');
    again.addEventListener('click', async () => {
      if (!confirm('Mandare di nuovo l\'email dell\'invio prog. ' + inv.prog + ' (' + inv.righe + ' righe)?')) return;
      again.disabled = true;
      try {
        const r = await post('/api/admin/invii/' + inv.id + '/reinvia', {});
        flash('Email dell\'invio prog. ' + inv.prog + ' mandata di nuovo a ' + r.to.join(', ') + '.'
          + (r.rifiutati.length ? ' Rifiutati dal server: ' + r.rifiutati.join(', ') + '.' : ''), r.rifiutati.length > 0);
      }
      catch (err) { flash(errText(err), true); }
      finally { again.disabled = false; }
    });
    return h('tr', null,
      h('td', { class: 'num' }, h('strong', { text: String(inv.prog) })),
      h('td', { text: fmtDate(inv.data_invio) }),
      h('td', { class: 'num', text: String(inv.settimana) }),
      h('td', { text: MESI[inv.mese - 1] + ' ' + inv.anno }),
      h('td', { class: 'num', text: String(inv.righe) }),
      h('td', { text: inv.sent_by }),
      h('td', { text: inv.recipients.join(', ') }),
      h('td', null, esito(inv)),
      h('td', null, h('div', { class: 'acts' },
        h('a', { class: 'tb sm', href: '/api/admin/invii/' + inv.id + '/pdf', target: '_blank', rel: 'noopener' }, 'PDF'),
        inv.scansioni ? h('a', { class: 'tb sm', href: '/api/admin/invii/' + inv.id + '/scansioni.pdf', target: '_blank', rel: 'noopener',
          title: inv.scansioni + ' scansioni, nello stesso ordine delle righe' }, 'Scansioni') : null,
        h('a', { class: 'tb sm', href: '/api/admin/export.xlsx?anno=' + inv.anno + '&invio_prog=' + inv.prog }, 'Excel'),
        again)));
  });
  const listCard = h('section', { class: 'card wide' },
    h('h2', { text: 'Invii effettuati' }),
    data.items.length ? h('div', { class: 'scrollx' }, h('table', { class: 'lt' },
      h('thead', null, h('tr', null, ['Invio prog.', 'Data invio', 'Sett.', 'Mese', 'Righe', 'Inviato da', 'Destinatari', 'Esito', ''].map(t => h('th', { scope: 'col', text: t })))),
      h('tbody', null, rows))) : h('p', { class: 'sub', text: 'Nessun invio ancora.' }));

  // --- export Excel
  const y = new Date().getFullYear();
  const anno = h('select', { name: 'anno' }, [y, y - 1, y - 2, y - 3].map(v => h('option', { value: v, text: String(v) })));
  const stato = h('select', { name: 'stato' },
    h('option', { value: 'inviate', text: 'Solo righe inviate (come il registro)' }),
    h('option', { value: 'tutte', text: 'Tutte le righe, anche non ancora inviate' }));
  const dl = h('a', { class: 'tb primary', href: '#' }, 'Scarica Excel');
  const setDl = () => { dl.href = '/api/admin/export.xlsx?anno=' + anno.value + '&stato=' + stato.value; };
  anno.addEventListener('change', setDl); stato.addEventListener('change', setDl); setDl();
  const xlCard = h('section', { class: 'card' },
    h('h2', { text: 'Export Excel del registro' }),
    h('p', { class: 'sub', text: 'Foglio «Registro Protocollo» con intestazioni, colori, font e ordine colonne dell\'originale, senza le colonne nascoste.' }),
    h('div', { class: 'row-form' }, field('Anno', anno), field('Righe', stato), h('div', { class: 'tools' }, dl)));

  const flashBox = h('div', { id: 'adm-flash', class: 'msg', role: 'status', 'aria-live': 'polite', hidden: true });
  return h('div', null,
    h('div', { class: 'adm-head' }, h('div', null, h('h1', { text: 'Invii ed export' }),
      h('p', { class: 'sub', text: 'Invio delle anomalie validate a FILENI con il PDF in allegato, nuovi invii e download del registro.' }))),
    flashBox,
    h('div', { class: 'adm-grid' }, newCard, xlCard, listCard));
}

function esito(inv) {
  if (inv.esito === 'inviato') return h('span', { class: 'pill ok', text: 'Inviato' });
  if (inv.esito === 'inviato_parziale') return h('span', { class: 'pill no', title: 'Rifiutati: ' + inv.rifiutati.join(', '), text: 'Rifiutati ' + inv.rifiutati.length });
  if (inv.esito === 'in_corso') return h('span', { class: 'pill no', title: 'Invio interrotto (es. riavvio durante l\'email): verifica con FILENI se è arrivato', text: 'Esito incerto' });
  return h('span', { class: 'pill', text: inv.esito });
}

function flash(text, isErr) {
  const el = document.getElementById('adm-flash');
  if (!el) return;
  el.hidden = false;
  el.className = 'msg ' + (isErr ? 'err' : 'ok');
  el.textContent = text;
  el.scrollIntoView({ block: 'nearest' });
}

// ================================================================== AMMINISTRAZIONE
async function pageAdmin() {
  const [users, causali, smtp] = await Promise.all([get('/api/admin/users'), get('/api/admin/causali'), get('/api/admin/settings/smtp')]);
  return h('div', null,
    h('div', { class: 'adm-head' }, h('div', null, h('h1', { text: 'Amministrazione' }),
      h('p', { class: 'sub', text: 'Utenti, elenco delle causali e impostazioni email.' }))),
    h('div', { id: 'adm-flash', class: 'msg', role: 'status', 'aria-live': 'polite', hidden: true }),
    h('div', { class: 'adm-grid' }, usersCard(users.items), causaliCard(causali.items), smtpCard(smtp)));
}

// ------------------------------------------------------------------ utenti
function usersCard(items) {
  const msg = msgBox();
  let editing = null;
  const fName = h('input', { name: 'display_name', maxlength: 60, autocomplete: 'off' });
  const fUser = h('input', { name: 'username', maxlength: 40, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false' });
  const fRole = h('select', { name: 'role' }, h('option', { value: 'operatore', text: 'Operatore' }), h('option', { value: 'admin', text: 'Amministratore' }));
  const fPass = h('input', { name: 'password', maxlength: 128, autocomplete: 'off', spellcheck: 'false', value: tempPassword() });
  const passField = field('Password provvisoria', fPass, 'Da comunicare all\'utente: al primo accesso dovrà cambiarla.');
  const fScan = h('input', { type: 'checkbox', name: 'scansioni', checked: true });
  const fUnico = h('input', { type: 'checkbox', name: 'scansioni_file_unico' });
  const scanField = h('div', { class: 'field checks', hidden: true },
    h('label', null, fScan, ' Può caricare le scansioni dei documenti (Allegato PTF e allegati rivendita)'),
    h('label', null, fUnico, ' File unico con tutti i documenti, abbinati alle righe con OCR (funzione in preparazione: per ora non cambia nulla)'));
  const title = h('h3', { class: 'sub', text: 'Nuovo utente' });
  const save = h('button', { type: 'submit', class: 'tb primary' }, 'Crea utente');
  const cancel = h('button', { type: 'button', class: 'tb', hidden: true }, 'Annulla');
  const form = h('form', { class: 'row-form', novalidate: true },
    field('Nome visualizzato', fName), field('Nome utente', fUser, '3–40 caratteri: lettere, cifre, . _ -'),
    field('Ruolo', fRole), passField, scanField, h('div', { class: 'tools' }, save, cancel));

  function reset() {
    editing = null; form.reset(); fPass.value = tempPassword(); passField.hidden = false; scanField.hidden = true;
    title.textContent = 'Nuovo utente'; save.textContent = 'Crea utente'; cancel.hidden = true; markErrors(form, {});
  }
  cancel.addEventListener('click', () => { reset(); msg.show(''); });
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const body = { display_name: fName.value.trim(), username: fUser.value.trim(), role: fRole.value };
    if (!body.display_name || !body.username) { msg.show('Nome visualizzato e nome utente sono obbligatori.'); return; }
    save.disabled = true;
    try {
      if (editing) {
        body.scansioni = fScan.checked;
        body.scansioni_file_unico = fUnico.checked;
        await put('/api/admin/users/' + editing.id, body);
        if (ctx.onUsersChanged) ctx.onUsersChanged();
        reopenAdmin('Utente «' + body.display_name + '» aggiornato.');
      } else {
        body.password = fPass.value;
        await post('/api/admin/users', body);
        if (ctx.onUsersChanged) ctx.onUsersChanged();
        reopenAdmin('Utente «' + body.username + '» creato. Password provvisoria da comunicare: ', fPass.value);
      }
    } catch (err) {
      const errs = err.errors || (err.detail && Array.isArray(err.detail) ? null : null);
      markErrors(form, errs || {});
      msg.show(errText(err));
    } finally { save.disabled = false; }
  });

  const rows = items.map(u => {
    const edit = h('button', { type: 'button', class: 'tb sm' }, 'Modifica');
    edit.addEventListener('click', () => {
      editing = u; fName.value = u.display_name; fUser.value = u.username; fRole.value = u.role;
      passField.hidden = true; title.textContent = 'Modifica «' + u.display_name + '»'; save.textContent = 'Salva modifiche';
      scanField.hidden = false; fScan.checked = u.scansioni !== false; fUnico.checked = !!u.scansioni_file_unico;
      cancel.hidden = false; msg.show(''); fName.focus();
    });
    const toggle = h('button', { type: 'button', class: 'tb sm' }, u.active ? 'Disattiva' : 'Riattiva');
    toggle.addEventListener('click', async () => {
      if (u.active && !confirm('Disattivare «' + u.display_name + '»? Le sue sessioni verranno chiuse e non potrà più accedere.')) return;
      try { await put('/api/admin/users/' + u.id, { active: !u.active }); reopenAdmin('Utente «' + u.display_name + '» ' + (u.active ? 'disattivato' : 'riattivato') + '.'); }
      catch (err) { flash(errText(err), true); }
    });
    const reset = h('button', { type: 'button', class: 'tb sm' }, 'Nuova password');
    reset.addEventListener('click', async () => {
      if (!confirm('Impostare una nuova password provvisoria per «' + u.display_name + '»? Dovrà cambiarla al prossimo accesso.')) return;
      const pw = tempPassword();
      try { await post('/api/admin/users/' + u.id + '/password', { password: pw }); reopenAdmin('Password provvisoria di «' + u.username + '»: ', pw); }
      catch (err) { flash(errText(err), true); }
    });
    return h('tr', { class: u.active ? '' : 'off' },
      h('td', null, h('strong', { text: u.display_name }), h('br'), h('span', { text: u.username })),
      h('td', null, h('span', { class: 'pill' + (u.role === 'admin' ? ' adm' : ''), text: u.role === 'admin' ? 'Amministratore' : 'Operatore' })),
      h('td', null, h('span', { class: 'pill ' + (u.active ? 'ok' : 'no'), text: u.active ? 'Attivo' : 'Disattivato' }),
        u.must_change_password ? h('span', { class: 'sub', text: ' · deve cambiare la password' }) : null,
        u.scansioni === false ? h('span', { class: 'sub', text: ' · scansioni non abilitate' }) : null,
        u.scansioni_file_unico ? h('span', { class: 'sub', text: ' · file unico OCR' }) : null),
      h('td', { text: fmtStamp(u.last_login_at) }),
      h('td', null, h('div', { class: 'acts' }, edit, toggle, reset)));
  });
  return h('section', { class: 'card wide' },
    h('h2', { text: 'Utenti' }),
    h('div', { class: 'scrollx' }, h('table', { class: 'lt' },
      h('thead', null, h('tr', null, ['Utente', 'Ruolo', 'Stato', 'Ultimo accesso', ''].map(t => h('th', { scope: 'col', text: t })))),
      h('tbody', null, rows))),
    title, form, msg);
}

function reopenAdmin(text, secret) {
  open(document.getElementById('page-admin'), 'admin', ctx).then(() => {
    const el = document.getElementById('adm-flash');
    if (!el) return;
    el.hidden = false;
    el.className = 'msg ok';
    el.textContent = text;
    if (secret) el.append(h('span', { class: 'secret', text: secret }));
    el.scrollIntoView({ block: 'nearest' });
  });
}

// ------------------------------------------------------------------ causali
function causaliCard(items) {
  const msg = msgBox();
  let editing = null;
  const fLabel = h('input', { name: 'label', maxlength: 60, autocomplete: 'off' });
  const fKind = h('select', { name: 'value_kind' }, Object.entries(KIND).map(([v, t]) => h('option', { value: v, text: t })));
  const fRiv = h('input', { type: 'checkbox', name: 'richiede_rivendita' });
  const fOrd = h('input', { type: 'number', name: 'sort_order', min: 0, max: 100000, inputmode: 'numeric' });
  const title = h('h3', { class: 'sub', text: 'Nuova causale' });
  const save = h('button', { type: 'submit', class: 'tb primary' }, 'Aggiungi causale');
  const cancel = h('button', { type: 'button', class: 'tb', hidden: true }, 'Annulla');
  const form = h('form', { class: 'row-form', novalidate: true },
    field('Causale', fLabel, 'Specifica: non «Reso» ma «Non ordinato».'),
    field('Valore richiesto', fKind, 'Importo o percentuale obbligatori nella griglia.'),
    field('Ordine', fOrd, 'Vuoto = in fondo'),
    h('label', { class: 'chk' }, fRiv, 'Richiede la rivendita'),
    h('div', { class: 'tools' }, save, cancel));
  const reset = () => {
    editing = null; form.reset(); title.textContent = 'Nuova causale'; save.textContent = 'Aggiungi causale';
    cancel.hidden = true; fKind.disabled = false; markErrors(form, {});
  };
  cancel.addEventListener('click', () => { reset(); msg.show(''); });
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const body = { label: fLabel.value.trim(), value_kind: fKind.value, richiede_rivendita: fRiv.checked };
    if (fOrd.value !== '') body.sort_order = parseInt(fOrd.value, 10);
    if (body.label.length < 2) { msg.show('Scrivi il nome della causale.'); return; }
    if (editing && editing.in_uso && body.value_kind === editing.value_kind) delete body.value_kind;
    save.disabled = true;
    try {
      if (editing) await put('/api/admin/causali/' + editing.id, body);
      else await post('/api/admin/causali', body);
      if (ctx.onCausaliChanged) ctx.onCausaliChanged();
      reopenAdmin('Causale «' + body.label + '» ' + (editing ? 'aggiornata.' : 'aggiunta.'));
    } catch (err) { msg.show(errText(err)); } finally { save.disabled = false; }
  });
  const rows = items.map(c => {
    const edit = h('button', { type: 'button', class: 'tb sm' }, 'Modifica');
    edit.addEventListener('click', () => {
      editing = c; fLabel.value = c.label; fKind.value = c.value_kind; fRiv.checked = c.richiede_rivendita; fOrd.value = c.sort_order;
      fKind.disabled = c.in_uso > 0; title.textContent = 'Modifica «' + c.label + '»'; save.textContent = 'Salva modifiche';
      cancel.hidden = false; msg.show(c.in_uso ? 'Causale già usata in ' + c.in_uso + ' righe: il tipo di valore non si può cambiare.' : ''); fLabel.focus();
    });
    const toggle = h('button', { type: 'button', class: 'tb sm' }, c.active ? 'Disattiva' : 'Riattiva');
    toggle.addEventListener('click', async () => {
      try {
        await put('/api/admin/causali/' + c.id, { active: !c.active });
        if (ctx.onCausaliChanged) ctx.onCausaliChanged();
        reopenAdmin('Causale «' + c.label + '» ' + (c.active ? 'disattivata: non compare più nella tendina, le righe che la usano restano valide.' : 'riattivata.'));
      } catch (err) { flash(errText(err), true); }
    });
    return h('tr', { class: c.active ? '' : 'off' },
      h('td', { class: 'num', text: String(c.sort_order) }),
      h('td', null, h('strong', { text: c.label })),
      h('td', { text: KIND[c.value_kind] || c.value_kind }),
      h('td', { text: c.richiede_rivendita ? 'Sì' : '' }),
      h('td', { class: 'num', text: String(c.in_uso) }),
      h('td', null, h('span', { class: 'pill ' + (c.active ? 'ok' : 'no'), text: c.active ? 'Attiva' : 'Disattivata' })),
      h('td', null, h('div', { class: 'acts' }, edit, toggle)));
  });
  return h('section', { class: 'card wide' },
    h('h2', { text: 'Causali' }),
    h('div', { class: 'scrollx' }, h('table', { class: 'lt' },
      h('thead', null, h('tr', null, ['Ordine', 'Causale', 'Valore', 'Rivendita obbligatoria', 'Righe', 'Stato', ''].map(t => h('th', { scope: 'col', text: t })))),
      h('tbody', null, rows))),
    title, form, msg);
}

// ------------------------------------------------------------------ email
function smtpCard(cfg) {
  const msg = msgBox();
  const list = a => (a || []).join(', ');
  const split = s => s.split(/[\s,;]+/).map(x => x.trim()).filter(Boolean);
  const host = h('input', { name: 'host', value: cfg.host, maxlength: 253, autocomplete: 'off', placeholder: 'smtp.esempio.it' });
  const port = h('input', { name: 'port', type: 'number', min: 1, max: 65535, value: cfg.port });
  const sec = h('select', { name: 'security' },
    h('option', { value: 'starttls', text: 'STARTTLS (porta 587)' }), h('option', { value: 'ssl', text: 'SSL/TLS (porta 465)' }),
    h('option', { value: 'none', text: 'Nessuna (sconsigliato)' }));
  sec.value = cfg.security;
  sec.addEventListener('change', () => { if (sec.value === 'ssl' && port.value === '587') port.value = '465'; if (sec.value === 'starttls' && port.value === '465') port.value = '587'; });
  const user = h('input', { name: 'username', value: cfg.username, maxlength: 254, autocomplete: 'off' });
  const pass = h('input', { name: 'password', type: 'password', maxlength: 512, autocomplete: 'new-password',
    placeholder: cfg.password_set ? '•••••••• (salvata: lascia vuoto per non cambiarla)' : '' });
  const clearPass = h('input', { type: 'checkbox' });
  const from = h('input', { name: 'from_addr', value: cfg.from_addr, maxlength: 254, autocomplete: 'off', placeholder: 'registro@esempio.it' });
  const fromName = h('input', { name: 'from_name', value: cfg.from_name, maxlength: 80 });
  const to = h('textarea', { name: 'to', maxlength: 2000 }); to.value = list(cfg.to);
  const cc = h('textarea', { name: 'cc', maxlength: 2000 }); cc.value = list(cfg.cc);
  const subj = h('input', { name: 'subject', value: cfg.subject, maxlength: 200 });
  const save = h('button', { type: 'submit', class: 'tb primary' }, 'Salva impostazioni');
  const form = h('form', { class: 'row-form', novalidate: true },
    field('Server SMTP', host), field('Porta', port), field('Sicurezza', sec),
    field('Utente SMTP', user), field('Password SMTP', pass),
    cfg.password_set ? h('label', { class: 'chk' }, clearPass, 'Cancella la password salvata') : null,
    field('Mittente (email)', from), field('Mittente (nome)', fromName),
    field('Destinatari', to, 'Separati da virgola o a capo.'), field('Copia (Cc)', cc),
    field('Oggetto', subj, 'Puoi usare {prog}, {data} e {righe}.'),
    h('div', { class: 'tools' }, save));
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const body = {
      host: host.value.trim(), port: parseInt(port.value, 10) || 587, security: sec.value, username: user.value.trim(),
      from_addr: from.value.trim(), from_name: fromName.value.trim(), to: split(to.value), cc: split(cc.value), subject: subj.value.trim(),
    };
    if (pass.value) body.password = pass.value;
    else if (clearPass.checked) body.password = '';
    save.disabled = true;
    try {
      await put('/api/admin/settings/smtp', body);
      reopenAdmin('Impostazioni email salvate.');
    } catch (err) { markErrors(form, err.errors); msg.show(errText(err) + (err.errors ? ': ' + Object.values(err.errors).join('; ') : '')); }
    finally { save.disabled = false; }
  });
  const testTo = h('input', { name: 'to', type: 'email', maxlength: 254, placeholder: 'vuoto = ai destinatari' });
  const testBtn = h('button', { type: 'button', class: 'tb' }, 'Invia email di prova');
  const testMsg = msgBox();
  testBtn.addEventListener('click', async () => {
    testBtn.disabled = true; testMsg.show('Invio in corso…', true);
    try { const r = await post('/api/admin/settings/smtp/test', testTo.value.trim() ? { to: testTo.value.trim() } : {}); testMsg.show('Email di prova inviata a ' + r.to.join(', ') + '.', true); }
    catch (err) { testMsg.show(errText(err)); } finally { testBtn.disabled = false; }
  });
  return h('section', { class: 'card wide' },
    h('h2', { text: 'Email (SMTP)' }),
    h('p', { class: 'sub', text: 'Server e destinatari per l\'invio delle anomalie validate. La password resta nel database cifrato e non viene mai mostrata.' }),
    form, msg,
    h('div', { class: 'row-form' }, field('Prova verso', testTo), h('div', { class: 'tools' }, testBtn)), testMsg);
}
