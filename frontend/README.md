# Frontend – Registro Anomalie (Fase 2)

JavaScript puro (moduli ES), nessuna build, nessuna dipendenza: i file di questa cartella sono
serviti così come sono dal backend FastAPI (`/`), stessa origine delle API.

```
index.html      unica pagina: accesso, cambio password, griglia, amministrazione
css/app.css     stile (fedele al mockup approvato); nessuno stile inline, per la CSP
js/api.js       fetch verso /api con cookie di sessione e header X-CSRF-Token
js/rules.js     regole di validazione della riga (copia di quelle del server, stessi messaggi)
js/grid.js      griglia stile Excel: tastiera, salvataggio della riga completa, stati, errori per campo
js/app.js       avvio, accesso, cambio password obbligatorio, navigazione (#inserimento, #mie, #admin)
js/admin.js     pagine dell'amministratore: invii ed export, utenti, causali, email
fonts/          Inter e Carlito (latin, woff2), licenza SIL OFL 1.1: nessuna richiesta a server esterni
```

## Cache del browser

Il backend (`backend/app/frontend.py`) riscrive i riferimenti relativi di `index.html` in
`/v/<versione>/...`, dove la versione è un'impronta del contenuto di questa cartella:

- `index.html`: `Cache-Control: no-cache` + `ETag`, a ogni apertura una sola richiesta (304 se uguale);
- JS, CSS e font sotto `/v/<versione>/`: `max-age` un anno + `immutable`, nessuna richiesta;
- dopo un aggiornamento (anche senza riavvio) cambia la versione, quindi gli URL: il browser scarica
  subito i file nuovi, senza svuotare la cache.

Nei file usare sempre percorsi **relativi** (`./api.js`, `../fonts/...`, `href="css/app.css"`), così
restano sotto lo stesso prefisso versionato.

## Comportamento della griglia

- Una riga si salva da sola quando il cursore passa a un'altra riga, con **Ctrl+S** o con «Salva riga»,
  solo se completa e valida (POST nuova, PUT con `row_version` se già salvata). Una riga incompleta
  non viene mai inviata al server.
- Errori per campo: quelli del browser compaiono subito; gli errori 422 del server finiscono sulla
  cella corrispondente. 409 (riga cambiata da altri, già validata) ricarica la riga dal server.
- Stati: Nuova, Incompleta, Non salvata, Salvataggio… (solo nel browser) e Da validare, Da correggere,
  Validata, Inviata (dal server). Validata/Inviata sono in sola lettura.
- La nota di correzione dell'amministratore compare nel riquadro di dettaglio della riga.
- Tastiera: Shift+Ins / Ctrl+' copiano la cella sopra, Ctrl+Shift+Ins l'intera riga, Invio/↓/↑
  cambiano riga, Ctrl+S salva.
- Blocchi Protocollo, Rivendita, Note e la densità compatta si scelgono dalla barra «Blocchi»
  (ricordati nel browser).
- «Riduci pannello» / «Pannello completo» (accanto alla riga dei messaggi, o **Alt+P** anche mentre si
  scrive in una cella) riduce il pannello in basso a un solo riquadro orizzontale: messaggio corrente,
  riga corrente con stato ed errori (e, per l'amministratore, la nota di correzione). Ridotto, la pagina
  occupa esattamente lo schermo e la griglia prende tutto lo spazio libero; il riquadro è alto
  `clamp(120px, 18vh, 180px)` (≤ 20% dello schermo da 600 px in su), scorre se il contenuto è lungo e resta
  agganciato in fondo. La scelta è ricordata per utente nel browser (`localStorage`,
  `registro.grid.panel.u<id>`): dipende dallo schermo in uso, quindi non va sul server.
- «Inserimento» mostra le righe aperte e quelle validate/inviate degli ultimi 30 giorni (data documento);
  «Le mie anomalie» tutte le proprie righe con filtri per stato, anno e data.

## Pagine dell'amministratore

- **Validazione** (`#validazione`): la stessa griglia con le righe di tutti gli operatori (filtri per
  stato, operatore, anno, date). L'amministratore può correggere le righe non ancora inviate
  (Ctrl+S), validarle una per una o tutte quelle mostrate, o rimandarle all'operatore con una nota.
- **Invii ed export** (`#invii`): righe validate da inviare, anteprima del PDF, «Invia ora» con
  Invio prog. proposto (modificabile), elenco degli invii con PDF, Excel e «Invia di nuovo»,
  export Excel dell'anno.
- **Amministrazione** (`#admin`): utenti (creazione con password provvisoria generata, modifica,
  disattivazione, nuova password), causali (aggiunta, modifica, ordine, flag rivendita, disattivazione)
  ed email SMTP con email di prova.
