// Regole di una riga del registro, lato browser (le stesse del mockup e del server).
// Il server resta autorevole: qui servono solo a mostrare subito gli errori sulla cella.

export const FIELDS = ['o_cod', 'o_den', 'o_doc', 'o_data', 'caus', 'cval', 'o_prod', 'o_um', 'o_qta',
  'r_cod', 'r_den', 'r_doc', 'r_data', 'r_um', 'r_qta', 'r_prezzo', 'r_sconto', 'note', 'ddt_n', 'ddt_firm'];
export const RIV_FIELDS = ['r_cod', 'r_den', 'r_doc', 'r_data', 'r_um', 'r_qta', 'r_prezzo', 'r_sconto'];
const RIV_REQUIRED = ['r_cod', 'r_den', 'r_um', 'r_qta', 'r_prezzo'];
const ORIG_REQUIRED = ['o_cod', 'o_den', 'o_doc', 'o_data', 'caus', 'o_prod', 'o_um', 'o_qta'];
// Campi numerici: l'API li restituisce col punto, la griglia li mostra con la virgola
export const NUM_FIELDS = ['cval', 'o_qta', 'r_qta', 'r_prezzo', 'r_sconto'];

export const LBL = {
  o_cod: 'Codice Cliente (K)', o_den: 'Denominazione Cliente (L)', o_doc: 'Documento (M)', o_data: 'Data (N)',
  caus: 'Causale (O)', cval: 'Valore causale', o_prod: 'Descrizione Prodotto (P)', o_um: 'U.M. (Q)', o_qta: 'Q.ta (Q)',
  r_cod: 'Rivendita · Codice Cliente (T)', r_den: 'Rivendita · Denominazione (U)', r_doc: 'Rivendita · Documento (V)',
  r_data: 'Rivendita · Data (W)', r_um: 'Rivendita · U.M. (X)', r_qta: 'Rivendita · Quantità (X)',
  r_prezzo: 'Rivendita · Prezzo (Y)', r_sconto: 'Rivendita · Sconto % (Z)',
  note: 'Altre note (AC)', ddt_n: 'N° DDT rivendita (AD)', ddt_firm: 'Copia DDT rivendita firmato (AE)',
  allegato_id: 'Allegato PTF (R)', r_allegato_id: 'Rivendita · allegati (AA)', r_all: 'Rivendita · allegati (AA)',
};
export const REQ = 'Campo obbligatorio';
export const RIVREQ = 'Rivendita compilata: obbligatori Codice, Denominazione, U.M., Quantità e Prezzo';
export const RIV2REQ = 'Obbligatorio con la causale «Richiesta rivendita ad altro cliente»';

// API ⇄ griglia: due campi hanno nomi diversi
export const API_TO_GRID = { causale_id: 'caus', causale_value: 'cval' };
export const GRID_TO_API = { caus: 'causale_id', cval: 'causale_value' };

// Prezzo della rivendita: oltre all'importo l'operatore può scrivere «listino» (maiuscole o
// minuscole). La riga si salva, ma il validatore deve sostituirlo con il prezzo prima di validare.
export const LISTINO = 'listino';
export const isListino = v => str(v).trim().toLowerCase() === LISTINO;
// mentre si scrive: «l», «li», … «listino»
const LISTINO_INCOMPLETO = 'Scrivi «listino» per intero, oppure un importo (es. 3,50)';
const LISTINO_PREFIX = /^l(i(s(t(i(no?)?)?)?)?)?$/i;

const num = v => parseFloat(String(v).replace(',', '.'));
const str = v => (v == null ? '' : String(v));

// Errori "di completezza" che non si mostrano finché l'utente non prova a salvare la riga
export function isQuietError(m) {
  return m === REQ || m === LISTINO_INCOMPLETO || m === RIVREQ || m === RIV2REQ || /inserisci/.test(m);
}

function qtaCheck(um, q, f, e) {
  if (!q || e[f]) return;
  if (um === 'cf' && !/^[1-9]\d{0,8}$/.test(q)) e[f] = 'Con cf solo numeri interi positivi (es. 4)';
  if (um === 'kg' && (!/^\d{1,9}([.,]\d{1,3})?$/.test(q) || !(num(q) > 0))) e[f] = 'Con kg un numero maggiore di 0, al massimo 3 decimali (es. 11,222)';
  if (!um) e.__um = true;
}

/** Valida una riga (valori come stringhe). causali: Map id → {value_kind, richiede_rivendita, label} */
export function validate(r, causali) {
  const e = {};
  ORIG_REQUIRED.forEach(f => { if (!str(r[f]).trim()) e[f] = REQ; });
  if (r.o_cod && !/^\d+$/.test(r.o_cod)) e.o_cod = 'Questo campo accetta solo cifre';
  if (r.o_doc && !/^\d+$/.test(r.o_doc)) e.o_doc = 'Questo campo accetta solo cifre';
  if (r.r_cod && !/^\d+$/.test(r.r_cod)) e.r_cod = 'Questo campo accetta solo cifre';
  const c = r.caus ? causali.get(String(r.caus)) : null;
  if (r.caus && !c) e.caus = 'Causale non più disponibile: scegline un\'altra';
  const k = c ? c.value_kind : 'none';
  const cval = str(r.cval).trim();
  if (k === 'eur') {
    if (!cval) e.cval = 'Prezzo €: inserisci l\'importo';
    else if (!/^\d{1,9}([.,]\d{1,2})?$/.test(cval)) e.cval = 'Solo numeri, al massimo 2 decimali';
    else if (!(num(cval) > 0)) e.cval = 'L\'importo deve essere maggiore di 0';
  } else if (k === 'percent') {
    if (!cval) e.cval = 'Sconto %: inserisci la percentuale';
    else if (!/^\d{1,9}([.,]\d{1,2})?$/.test(cval)) e.cval = 'Solo numeri, al massimo 2 decimali';
    else { const v = num(cval); if (!(v > 0 && v <= 100)) e.cval = 'Lo sconto deve essere tra 0 e 100'; }
  }
  qtaCheck(r.o_um, str(r.o_qta).trim(), 'o_qta', e);
  if (e.__um) { delete e.__um; if (!e.o_um) e.o_um = 'Scegli l\'unità di misura (cf o kg)'; }
  const any = RIV_FIELDS.some(f => str(r[f]).trim());
  if (c && c.richiede_rivendita) RIV_REQUIRED.forEach(f => { if (!str(r[f]).trim()) e[f] = RIV2REQ; });
  else if (any) RIV_REQUIRED.forEach(f => { if (!str(r[f]).trim()) e[f] = RIVREQ; });
  qtaCheck(r.r_um, str(r.r_qta).trim(), 'r_qta', e);
  if (e.__um) { delete e.__um; if (!e.r_um) e.r_um = 'Scegli l\'unità di misura (cf o kg)'; }
  const pz = str(r.r_prezzo).trim();
  if (pz && !e.r_prezzo && !isListino(pz)) {
    // parola a metà («lis…»): errore «silenzioso», in rosso solo quando si prova a salvare
    if (LISTINO_PREFIX.test(pz)) e.r_prezzo = LISTINO_INCOMPLETO;
    else if (/^[a-z]+$/i.test(pz)) e.r_prezzo = 'Scrivi un importo (es. 3,50) oppure «listino»';
    else if (!/^\d{1,9}([.,]\d{1,2})?$/.test(pz)) e.r_prezzo = 'Solo numeri, al massimo 2 decimali';
    else if (!(num(pz) > 0)) e.r_prezzo = 'Il prezzo deve essere maggiore di 0';
  }
  const sc = str(r.r_sconto).trim();
  if (sc) {
    if (!/^\d{1,9}([.,]\d{1,2})?$/.test(sc)) e.r_sconto = 'Solo numeri, al massimo 2 decimali';
    else { const v = num(sc); if (!(v > 0 && v <= 100)) e.r_sconto = 'Lo sconto deve essere tra 0 e 100'; }
  }
  return e;
}

const DEC2 = /^\d*([.,]\d{0,2})?$/;
const DEC3 = /^\d*([.,]\d{0,3})?$/;

/** Filtra quello che si digita: restituisce il valore oppure {rej: messaggio}. */
export function sanitize(f, v, r) {
  if (f === 'o_cod' || f === 'r_cod' || f === 'o_doc') return /^\d*$/.test(v) ? v : { rej: 'Questo campo accetta solo cifre' };
  if (f === 'o_qta' || f === 'r_qta') {
    const um = f === 'o_qta' ? r.o_um : r.r_um;
    // «nr» (numero di pezzi) equivale a cf
    if (/n/i.test(v) && /^[\d\s.,nr]*$/i.test(v)) return { rej: um === 'cf' ? '«nr» equivale a cf: scrivi solo il numero' : '«nr» equivale a cf: scegli cf in U.M. e scrivi solo il numero' };
    if (um === 'cf') return /^\d*$/.test(v) ? v : { rej: 'Con U.M. cf la quantità è un numero intero: niente virgola' };
    return DEC3.test(v) ? v : { rej: 'Quantità: solo numeri, al massimo 3 decimali' };
  }
  if (f === 'r_prezzo') {
    if (DEC2.test(v) || LISTINO_PREFIX.test(v.trim())) return v;
    return { rej: /[a-z]/i.test(v) ? 'Prezzo: un importo (es. 3,50) oppure la parola «listino»' : 'Solo numeri, al massimo 2 decimali' };
  }
  if (f === 'cval' || f === 'r_sconto') return DEC2.test(v) ? v : { rej: 'Solo numeri, al massimo 2 decimali' };
  return v;
}

export function isEmpty(r) { return FIELDS.every(f => !str(r[f]).trim()); }
