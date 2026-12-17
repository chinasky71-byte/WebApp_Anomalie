// Avvio dell'applicazione: accesso, cambio password obbligatorio, navigazione tra le pagine.
import { get, post, on, setCsrf, ApiError } from './api.js';
import { Grid } from './grid.js';

const $ = id => document.getElementById(id);
const VIEWS = ['view-loading', 'view-login', 'view-password', 'view-app'];
let me = null;
let grid = null;
let causaliLoaded = false;
let adminMod = null;
let pwVoluntary = false;

function show(view) { VIEWS.forEach(v => { $(v).hidden = v !== view; }); }

function formMsg(id, text, ok) {
  const el = $(id);
  el.hidden = !text;
  el.textContent = text || '';
  el.classList.toggle('ok', !!ok);
}

function initials(name) {
  const parts = String(name || '?').trim().split(/\s+/);
  return ((parts[0] || '?')[0] + (parts.length > 1 ? parts[parts.length - 1][0] : (parts[0][1] || ''))).toUpperCase();
}

// ------------------------------------------------------------------ sessione
on('unauthorized', () => {
  if (!me) return;
  formMsg('login-msg', 'La sessione è scaduta: accedi di nuovo.' + (grid && grid.hasUnsaved() ? ' Le righe non salvate restano sullo schermo.' : ''));
  $('login-user').value = me.username;
  show('view-login');
  $('login-pass').focus();
});
on('passwordRequired', () => { openPassword(false); });

async function boot() {
  try {
    const res = await get('/api/auth/me', { noAuthEvent: true });
    await enter(res);
  } catch (e) {
    show('view-login');
    $('login-user').focus();
  }
}

async function enter(res) {
  const prevUser = me ? me.id : null;
  me = res.user;
  setCsrf(res.csrf_token, res.user.id);
  if (me.must_change_password) { openPassword(false); return; }
  $('who-ini').textContent = initials(me.display_name);
  $('who-name').textContent = me.display_name;
  document.querySelectorAll('.adm-only').forEach(el => { el.hidden = me.role !== 'admin'; });
  show('view-app');
  if (grid && prevUser === me.id) {
    // Nuovo accesso dopo una sessione scaduta: la griglia (con le righe non salvate) resta com'è
    grid.setMsg('Accesso eseguito di nuovo: puoi riprendere da dove eri rimasto.', 'ok');
    if (lastPage !== currentPage()) await route();
    return;
  }
  grid = new Grid({ user: me, onSaveTime: t => { $('save-label').textContent = 'Ultimo salvataggio ' + t; } });
  causaliLoaded = false;
  await route();
}

// ------------------------------------------------------------------ accesso
$('login-form').addEventListener('submit', async e => {
  e.preventDefault();
  const username = $('login-user').value.trim();
  const password = $('login-pass').value;
  if (!username || !password) { formMsg('login-msg', 'Inserisci nome utente e password.'); return; }
  const btn = e.submitter || $('login-form').querySelector('button[type=submit]');
  btn.disabled = true;
  try {
    const res = await post('/api/auth/login', { username, password }, { noAuthEvent: true });
    $('login-pass').value = '';
    formMsg('login-msg', '');
    // Un altro utente sullo stesso browser: si riparte da zero, senza i dati del precedente
    if (me && me.id !== res.user.id) { if (grid) grid.leaving = true; location.hash = ''; location.reload(); return; }
    await enter(res);
  } catch (err) {
    $('login-pass').value = '';
    formMsg('login-msg', err instanceof ApiError ? err.message : 'Accesso non riuscito.');
    $('login-pass').focus();
  } finally {
    btn.disabled = false;
  }
});

// ------------------------------------------------------------------ password
function openPassword(voluntary) {
  pwVoluntary = voluntary;
  $('pw-title').textContent = voluntary ? 'Cambia la tua password' : 'Cambia la password';
  $('pw-intro').textContent = voluntary
    ? 'Scegli una nuova password: almeno 12 caratteri, senza il nome utente. Le altre sessioni aperte verranno chiuse.'
    : 'Al primo accesso (o dopo un ripristino) devi scegliere una password personale. Almeno 12 caratteri, senza il nome utente.';
  $('pw-cancel').hidden = !voluntary;
  $('pw-cur').labels[0].textContent = voluntary ? 'Password attuale' : 'Password attuale (provvisoria)';
  ['pw-cur', 'pw-new', 'pw-rep'].forEach(id => { $(id).value = ''; $(id).classList.remove('err'); });
  formMsg('pw-msg', '');
  show('view-password');
  $('pw-cur').focus();
}

$('pw-form').addEventListener('submit', async e => {
  e.preventDefault();
  const cur = $('pw-cur').value, nw = $('pw-new').value, rep = $('pw-rep').value;
  ['pw-cur', 'pw-new', 'pw-rep'].forEach(id => $(id).classList.remove('err'));
  if (!cur || !nw) { formMsg('pw-msg', 'Compila tutti i campi.'); return; }
  if (nw.length < 12) { $('pw-new').classList.add('err'); formMsg('pw-msg', 'La nuova password deve avere almeno 12 caratteri.'); return; }
  if (nw !== rep) { $('pw-rep').classList.add('err'); formMsg('pw-msg', 'Le due nuove password non coincidono.'); return; }
  const btn = $('pw-form').querySelector('button[type=submit]');
  btn.disabled = true;
  try {
    await post('/api/auth/password', { current_password: cur, new_password: nw });
    const res = await get('/api/auth/me');
    ['pw-cur', 'pw-new', 'pw-rep'].forEach(id => { $(id).value = ''; });
    await enter(res);
    if (grid) grid.setMsg('Password cambiata.', 'ok');
  } catch (err) {
    if (err.status === 400) $('pw-cur').classList.add('err');
    if (err.status === 422) $('pw-new').classList.add('err');
    formMsg('pw-msg', err instanceof ApiError ? err.message : 'Cambio password non riuscito.');
  } finally {
    btn.disabled = false;
  }
});
$('pw-cancel').addEventListener('click', () => { if (pwVoluntary) show('view-app'); });
$('pw-logout').addEventListener('click', logout);
$('btn-pw').addEventListener('click', () => openPassword(true));
$('btn-logout').addEventListener('click', logout);

async function logout() {
  if (grid && grid.hasUnsaved() && !confirm('Ci sono righe non salvate che andranno perse. Uscire comunque?')) return;
  try { await post('/api/auth/logout', {}, { noAuthEvent: true }); } catch (e) { /* già uscito */ }
  if (grid) grid.leaving = true;
  me = null; grid = null; setCsrf(null);
  // Ricarica la pagina: nessun dato dell'utente precedente resta in memoria
  location.hash = '';
  location.reload();
}

// ------------------------------------------------------------------ pagine
function currentPage() {
  const h = location.hash.replace('#', '');
  if (h === 'mie') return 'mie';
  if (me && me.role === 'admin' && ['validazione', 'invii', 'admin'].includes(h)) return h;
  return 'inserimento';
}

let routing = false;
let pendingRoute = false;
let lastPage = null;
async function route() {
  if (!me || !grid) return;
  if (routing) { pendingRoute = true; return; }
  const page = currentPage();
  if (lastPage && lastPage !== page && grid.hasUnsaved()
      && !confirm('Ci sono righe non salvate: cambiando pagina andranno perse. Continuare?')) {
    history.replaceState(null, '', '#' + (lastPage === 'inserimento' ? 'inserimento' : lastPage));
    return;
  }
  routing = true;
  try {
    document.querySelectorAll('[data-nav]').forEach(a => {
      if (a.dataset.nav === page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    const other = page === 'invii' || page === 'admin';
    $('page-grid').hidden = other;
    $('view-app').classList.toggle('on-grid', !other);
    $('page-admin').hidden = !other;
    $('grid-foot').hidden = other;
    if (!causaliLoaded) {
      const c = await get('/api/causali');
      grid.setCausali(c.items);
      causaliLoaded = true;
    }
    if (other) {
      if (!adminMod) adminMod = await import('./admin.js');
      await adminMod.open($('page-admin'), page, {
        me,
        onCausaliChanged: () => { causaliLoaded = false; },
        onUsersChanged: () => { operatorsLoaded = false; },
      });
    } else if (page === 'mie' || page === 'validazione') {
      const adm = page === 'validazione';
      $('grid-title').textContent = adm ? 'Validazione anomalie' : 'Le mie anomalie';
      $('grid-sub').textContent = adm
        ? 'Righe di tutti gli operatori. Puoi correggerle (Ctrl+S salva), validarle o rimandarle all\'operatore con una nota.'
        : 'Tutte le righe che hai inserito. Le righe da correggere o da validare si possono ancora modificare.';
      $('grid-tools').hidden = true;
      $('adm-tools').hidden = !adm;
      $('grid-filters').hidden = false;
      document.querySelectorAll('.adm-f').forEach(el => { el.hidden = !adm; });
      if (adm) await loadOperators();
      setStatusDefault(adm);
      await grid.load(adm ? 'admin' : 'mie', readFilters());
    } else {
      $('grid-title').textContent = 'Inserimento anomalie';
      $('grid-sub').textContent = 'Registro Protocollo · ogni riga completa si salva da sola quando passi alla riga successiva e va all\'amministratore per la validazione.';
      $('grid-tools').hidden = false;
      $('adm-tools').hidden = true;
      $('grid-filters').hidden = true;
      await grid.load('ins');
    }
    lastPage = page;
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return;
    if (grid) grid.setMsg('Caricamento non riuscito: ' + (err.message || err), 'err');
  } finally {
    routing = false;
  }
  // un cambio di pagina arrivato mentre si caricava la precedente
  if (pendingRoute) { pendingRoute = false; route(); }
}

function readFilters() {
  return { status: $('f-status').value, op: $('f-op').value, anno: $('f-anno').value, da: $('f-da').value, a: $('f-a').value };
}

// Lo stato proposto cambia tra «Le mie anomalie» (tutte) e «Validazione» (da validare)
let statusMode = null;
function setStatusDefault(adm) {
  const mode = adm ? 'adm' : 'mie';
  if (statusMode === mode) return;
  statusMode = mode;
  $('f-status').value = adm ? 'da_validare' : '';
  $('f-anno').value = adm ? '' : String(new Date().getFullYear());
}

let operatorsLoaded = false;
async function loadOperators() {
  if (operatorsLoaded) return;
  const res = await get('/api/admin/users');
  const sel = $('f-op');
  const keep = sel.value;
  sel.length = 1;
  res.items.forEach(u => {
    const o = document.createElement('option');
    o.value = String(u.id);
    o.textContent = u.display_name + (u.active ? '' : ' (disattivato)');
    sel.appendChild(o);
  });
  sel.value = keep;
  if (sel.value !== keep) sel.value = '';
  operatorsLoaded = true;
}
(function initFilters() {
  const sel = $('f-anno');
  const y = new Date().getFullYear();
  const o0 = document.createElement('option'); o0.value = ''; o0.textContent = 'Tutti'; sel.appendChild(o0);
  for (let k = y; k >= y - 4; k--) {
    const o = document.createElement('option'); o.value = String(k); o.textContent = String(k); sel.appendChild(o);
  }
  sel.value = String(y);
  const reload = () => {
    const page = currentPage();
    if (!grid || (page !== 'mie' && page !== 'validazione')) return;
    if (grid.hasUnsaved() && !confirm('Ci sono modifiche non salvate: ricaricando andranno perse. Continuare?')) return;
    grid.load(page === 'validazione' ? 'admin' : 'mie', readFilters())
      .catch(err => { if (err.status !== 401) grid.setMsg('Caricamento non riuscito: ' + err.message, 'err'); });
  };
  ['f-status', 'f-op', 'f-anno', 'f-da', 'f-a'].forEach(id => $(id).addEventListener('change', reload));
  $('btn-reload').addEventListener('click', reload);
})();

window.addEventListener('hashchange', route);
boot();
