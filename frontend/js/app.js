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
  $('nav-admin').hidden = me.role !== 'admin';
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
  if (h === 'admin' && me && me.role === 'admin') return 'admin';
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
    $('page-grid').hidden = page === 'admin';
    $('page-admin').hidden = page !== 'admin';
    $('grid-foot').hidden = page === 'admin';
    if (!causaliLoaded) {
      const c = await get('/api/causali');
      grid.setCausali(c.items);
      causaliLoaded = true;
    }
    if (page === 'admin') {
      if (!adminMod) adminMod = await import('./admin.js');
      await adminMod.open($('page-admin'), me);
    } else if (page === 'mie') {
      $('grid-title').textContent = 'Le mie anomalie';
      $('grid-sub').textContent = 'Tutte le righe che hai inserito. Le righe da correggere o da validare si possono ancora modificare.';
      $('grid-tools').hidden = true;
      $('grid-filters').hidden = false;
      await grid.load('mie', readFilters());
    } else {
      $('grid-title').textContent = 'Inserimento anomalie';
      $('grid-sub').textContent = 'Registro Protocollo · ogni riga completa si salva da sola quando passi alla riga successiva e va all\'amministratore per la validazione.';
      $('grid-tools').hidden = false;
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
  return { status: $('f-status').value, anno: $('f-anno').value, da: $('f-da').value, a: $('f-a').value };
}
(function initFilters() {
  const sel = $('f-anno');
  const y = new Date().getFullYear();
  const o0 = document.createElement('option'); o0.value = ''; o0.textContent = 'Tutti'; sel.appendChild(o0);
  for (let k = y; k >= y - 4; k--) {
    const o = document.createElement('option'); o.value = String(k); o.textContent = String(k); sel.appendChild(o);
  }
  sel.value = String(y);
  ['f-status', 'f-anno', 'f-da', 'f-a'].forEach(id => $(id).addEventListener('change', () => {
    if (!grid || currentPage() !== 'mie') return;
    if (grid.hasUnsaved() && !confirm('Ci sono modifiche non salvate: cambiando filtro andranno perse. Continuare?')) return;
    grid.load('mie', readFilters()).catch(err => grid.setMsg('Caricamento non riuscito: ' + err.message, 'err'));
  }));
})();

window.addEventListener('hashchange', route);
boot();
