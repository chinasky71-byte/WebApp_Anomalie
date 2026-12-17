# Backend – Registro Anomalie (Fase 1)

Python 3.11 + FastAPI/Uvicorn (1 worker) + SQLite cifrato con **SQLCipher 4 (AES-256)**.
Un solo processo, nessun DBMS esterno, nessun container: pensato per Raspberry Pi 4 (OS 64 bit).

## Avvio rapido (sviluppo)

```bash
cd backend
python3.11 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# chiave del database: file leggibile solo dall'utente (chmod 400), mai nel repository
python -m app.cli gen-key > ~/registro.key && chmod 400 ~/registro.key
export REGISTRO_DB_KEY_FILE=~/registro.key
export REGISTRO_DB_PATH=./data/registro.db
export REGISTRO_COOKIE_SECURE=0          # solo in sviluppo su http://localhost

python -m app.cli migrate                # crea lo schema e le 11 causali iniziali
python -m app.cli create-admin admin     # chiede la password a terminale
python -m app.cli serve                  # http://127.0.0.1:8000

pytest                                   # test automatici
```

In produzione il backend ascolta solo su `127.0.0.1` dietro Caddy (HTTPS); `serve` abilita già
`--proxy-headers` fidandosi solo di `127.0.0.1`, così il limite sui login vede l'IP reale.

## Configurazione (variabili d'ambiente)

| Variabile | Default | Note |
|---|---|---|
| `REGISTRO_DB_KEY_FILE` | — | File con la chiave (64 cifre esadecimali = chiave grezza AES-256, altrimenti passphrase). Rifiutato se leggibile da altri utenti |
| `REGISTRO_DB_KEY` | — | Alternativa al file (es. da systemd `LoadCredential`) |
| `REGISTRO_DB_PATH` | `data/registro.db` | |
| `REGISTRO_COOKIE_SECURE` | `1` | Con `1` il cookie è `__Host-registro_session; Secure; HttpOnly; SameSite=Strict` |
| `REGISTRO_ALLOWED_ORIGINS` | — | Origini extra ammesse oltre all'host servito (separate da virgola) |
| `REGISTRO_SESSION_IDLE_MINUTES` / `_ABSOLUTE_HOURS` | `30` / `8` | Scadenza per inattività / assoluta |
| `REGISTRO_LOGIN_MAX_FAILURES` / `_WINDOW_MINUTES` | `5` / `15` | Blocco progressivo (1, 2, 4… min, max 15) per utente e per IP |
| `REGISTRO_ARGON2_TIME_COST` / `_MEMORY_KIB` / `_PARALLELISM` | `3` / `65536` / `4` | Argon2id, profilo RFC 9106; da tarare sul Pi (< 0,5 s) |

Senza chiave l'applicazione non parte.

## Struttura

```
app/
  config.py        configurazione e lettura sicura del file chiave
  db.py            connessione SQLCipher (una sola, con lock), transazioni, migrazioni
  migrations/      script SQL numerati, applicati all'avvio
  security.py      Argon2id, sessioni lato server, CSRF, limite tentativi di login
  deps.py          dipendenze FastAPI: utente, CSRF automatico, ruoli
  validation.py    regole di una riga del registro (le stesse del mockup, stessi messaggi)
  audit.py         audit log append-only
  routers/         auth, causali, anomalie, admin, invii (Fase 3)
  reports.py       PDF dell'invio ed export Excel
  mailer.py        impostazioni SMTP e invio email
  cli.py           gen-key, migrate, create-admin, serve
tests/             test automatici (pytest)
```

## API (Fase 1)

Tutte le risposte sono JSON. Ogni richiesta che modifica dati richiede il cookie di sessione e
l'header `X-CSRF-Token` (restituito da login e `/api/auth/me`); se il browser manda `Origin`,
deve coincidere con l'host.

| Metodo | Percorso | Ruolo | Funzione |
|---|---|---|---|
| POST | `/api/auth/login` | pubblico | `{username, password}` → `{user, csrf_token}` + cookie |
| POST | `/api/auth/logout` | autenticato | chiude la sessione |
| GET | `/api/auth/me` | autenticato | utente corrente e token CSRF |
| POST | `/api/auth/password` | autenticato | `{current_password, new_password}`; obbligatorio al primo accesso |
| GET | `/api/causali` | autenticato | causali attive per la tendina (`value_kind`: none/eur/percent, `richiede_rivendita`) |
| GET | `/api/anomalie` | autenticato | elenco; l'operatore vede solo le proprie. Filtri: `status` (anche più stati separati da virgola), `created_by` (admin), `anno`, `invio_prog`, `data_da`, `data_a`, `limit`, `offset`. Include `counts` per stato |
| GET | `/api/anomalie/{id}` | proprietario o admin | una riga |
| POST | `/api/anomalie` | operatore, admin | salva una riga **completa** → stato `da_validare` |
| PUT | `/api/anomalie/{id}` | proprietario o admin | riga completa + `row_version`; 409 se cambiata da altri |
| DELETE | `/api/anomalie/{id}` | proprietario o admin | cancellazione logica, solo prima della validazione (admin: prima dell'invio) |
| POST | `/api/allegati?nome=` | operatore (se abilitato), admin | corpo = il file (JPG, PNG, HEIC, WebP, PDF ≤ 10 pagine, max 20 MB); compresso in un processo separato → `{id, pagine, bytes, bytes_originale, …}`. Si collega a una riga con `allegato_id` (colonna R) o `r_allegato_id` (rivendita, AA) |
| GET | `/api/allegati/{id}` · `/api/allegati/{id}/pagine/{n}.jpg` | chi l'ha caricato, chi ha righe che lo usano, admin | dati e pagine JPEG |
| GET | `/api/admin/invii/anteprima-scansioni.pdf` · `/api/admin/invii/{id}/scansioni.pdf` | admin | secondo allegato dell'email: scansioni nell'ordine dei numeri N./All. del PDF principale |

Scansioni: pagine A4 a 150 dpi, grigio con fondo pulito se il documento è in bianco e nero, a colori se
ci sono annotazioni colorate; 150–250 KB a pagina. Il processo di compressione ha tetti di memoria
(420 MB di spazio di indirizzamento) e CPU, `oom_score_adj` 1000 e, dove il kernel lo offre, Landlock
(nessun accesso ai file). Le scansioni caricate e mai collegate a una riga si cancellano dopo 24 ore;
quelle di righe inviate restano per sempre. Tetto dell'email: `REGISTRO_EMAIL_MAX_MB` (default 18, dopo la
codifica base64).
| POST | `/api/admin/anomalie/validate` | admin | `{items: [{id, row_version}]}`, tutto o niente |
| POST | `/api/admin/anomalie/{id}/request-correction` | admin | `{note, row_version}` → `da_correggere` |
| GET/POST | `/api/admin/users` | admin | elenco / crea operatore (password provvisoria, cambio obbligatorio) |
| PUT | `/api/admin/users/{id}` | admin | username, nome, ruolo, attivo (disattivare chiude le sessioni) |
| POST | `/api/admin/users/{id}/password` | admin | reimposta password provvisoria |
| GET/POST | `/api/admin/causali` | admin | elenco completo con `in_uso` / nuova causale |
| PUT | `/api/admin/causali/{id}` | admin | rinomina, riordina, flag, disattiva |
| GET | `/api/admin/audit` | admin | audit log, filtri `entity`, `entity_id`, `user_id`, `action` |
| GET | `/api/health` | pubblico | stato per systemd |

### Fase 3: invii, PDF, export Excel, email

| Metodo | Percorso | Funzione |
|---|---|---|
| GET/PUT | `/api/admin/settings/smtp` | server, porta, sicurezza (`starttls`/`ssl`/`none`; `none` con password solo verso localhost), utente, mittente, destinatari `to`/`cc`, oggetto (solo `{prog}`, `{data}`, `{righe}`). La password non viene mai restituita (`password_set`); nel PUT `password` assente = invariata, `""` = cancellata |
| POST | `/api/admin/settings/smtp/test` | email di prova (`{to}` facoltativo) |
| GET | `/api/admin/invii` | invii registrati + righe validate da inviare (`pending` con `row_version`), `next_prog`, `smtp_ready` |
| GET | `/api/admin/invii/anteprima.pdf` | PDF delle righe validate non ancora inviate |
| POST | `/api/admin/invii` | `{items: [{id, row_version}], prog?}`: prenota l'invio (righe subito `inviata`, quindi bloccate), numera gli allegati, genera e salva il PDF, manda l'email; **se l'email non parte la prenotazione si annulla** e le righe tornano `validata`. Esito `inviato`, `inviato_parziale` (alcuni destinatari rifiutati) o `in_corso` (interrotto durante l'email: esito incerto) |
| GET | `/api/admin/invii/{id}/pdf` | il PDF esattamente come è stato inviato |
| POST | `/api/admin/invii/{id}/reinvia` | rimanda l'email di un invio («filtrando per Invio prog.») con lo stesso PDF |
| GET | `/api/admin/export.xlsx` | foglio «Registro Protocollo»; filtri `anno`, `invio_prog`, `stato=inviate\|tutte` |

- **PDF** (fpdf2): A4 orizzontale, intestazioni a blocchi come il registro, note e DDT su una riga
  sotto la riga a cui si riferiscono (mai separate a fine pagina), numero di pagina.
- **Excel** (XlsxWriter): stesso ordine, colori (`#99FFCC`, `#CCFFFF`, `#FFFF00`, separatore nero),
  font (Calibri 9, Wingdings `ü` rosso per «Invio Effettuato», Cambria per AD/AE) e larghezze
  dell'originale, **senza le colonne nascoste D, H, I, J**. Quantità come numero con l'unità nel
  formato (`11,222 kg`, `4 cf`), prezzo e sconto della causale nel testo della causale. Ogni testo
  è scritto come stringa: niente formule (protezione da formula injection).
- **Numeri degli allegati** (R e AA): progressivi nell'invio; righe dello stesso documento
  condividono il numero, la rivendita prende il successivo (condiviso tra righe dello stesso DDT).
- L'email parte fuori dal lock del database: gli operatori possono salvare durante l'invio.

### Una riga del registro

I nomi dei campi sono quelli della griglia del mockup. I numeri si mandano come testo, con
virgola o punto (`"11,222"`); l'API li restituisce normalizzati col punto (`"11.222"`).

```json
{
  "o_cod": "38370", "o_den": "AMENDOLA", "o_doc": "374531", "o_data": "2026-12-10",
  "causale_id": 3, "causale_value": "", "o_prod": "PRD 107481", "o_um": "kg", "o_qta": "11,222",
  "r_cod": "", "r_den": "", "r_doc": "", "r_data": "", "r_um": "", "r_qta": "", "r_prezzo": "", "r_sconto": "",
  "note": "", "ddt_n": "", "ddt_firm": ""
}
```

In risposta ci sono anche `id`, `status`, `row_version`, `correction_note`, `created_by`,
il blocco Protocollo in sola lettura (`invio_effettuato`, `data_invio`, `invio_prog`, `settimana`,
`mese`, `agente`) e `o_allegato_n` / `r_allegati_n` (numerati all'invio, Fase 3).

Se la riga non è valida la risposta è **422** con gli errori per campo, con gli stessi messaggi
del mockup, così la griglia li mostra sulla cella:

```json
{"detail": {"message": "Riga non salvata: 2 campi da sistemare. Nessuna riga parziale viene registrata.",
            "errors": {"o_qta": "Con cf solo numeri interi positivi (es. 4)", "causale_value": "Sconto %: inserisci la percentuale"}}}
```

### Regole di validazione (server, autorevoli)

- Obbligatori: Codice Cliente, Denominazione, Documento, Data, Causale, Descrizione Prodotto, U.M., Q.ta.
- Codice Cliente (origine e rivendita) e Documento origine: solo cifre.
- `cf`: solo interi positivi. `kg`: maggiore di 0, al massimo 3 decimali.
- Causale con valore: `Prezzo €` importo > 0 con max 2 decimali; `Sconto %` tra 0 (escluso) e 100.
  Una causale senza valore non accetta un valore.
- Causale con `richiede_rivendita` («Richiesta rivendita ad altro cliente»), **oppure** rivendita
  compilata anche solo in parte: obbligatori Codice Cliente, Denominazione, U.M., Quantità, Prezzo.
  Documento, Data e Sconto % restano facoltativi.
- Lunghezze massime, date reali, niente caratteri di controllo, campi sconosciuti rifiutati.
- Le stesse regole principali sono anche vincoli `CHECK` nel database.

### Stati di una riga

`da_validare` → (admin) `validata` → (invio, Fase 3) `inviata`.
L'admin può rimandare una riga `da_validare` o `validata` in `da_correggere` con una nota; quando
l'operatore la salva corretta torna `da_validare`. Le righe `validata` e `inviata` sono in sola
lettura per l'operatore; `inviata` è in sola lettura per tutti. Gli stati «Nuova», «Incompleta» e
«Non salvata» del mockup esistono solo nel browser: una riga entra nel database solo completa.
