# Raggiungere il Registro Anomalie da Internet (sedi distaccate)

Il Raspberry Pi resta in ufficio e continua a servire la rete locale su `https://registro.local`.
Per i PC delle sedi distaccate ci sono **due modalità**, pronte entrambe; si passa dall'una
all'altra con un solo comando, senza modificare file:

| | **A. DDNS** (fase di test) | **B. Cloudflare Tunnel** (produzione) |
|---|---|---|
| Costo | gratis | dominio proprio ~10-12 €/anno; Cloudflare Zero Trust gratis fino a 50 utenti |
| Router | porta 443 aperta (più la 80 con il filtro per paese) | **nessuna porta aperta** |
| Chi può arrivare alla pagina di login | chiunque da Internet (con il filtro: solo IP italiani) | solo le email autorizzate, dopo un codice via email (Cloudflare Access) |
| Certificato HTTPS | Let's Encrypt, rinnovato da Caddy | Cloudflare |
| Funziona con IP pubblico condiviso (CGNAT) | **no** | sì |
| RAM in più sul Pi | ~40-60 MB (fail2ban) | ~30-60 MB (cloudflared) |

Tutti i comandi si lanciano sul Pi (via SSH) dalla cartella `/opt/registro-anomalie`:

```bash
sudo deploy/accesso-remoto.sh stato                       # cosa è attivo adesso
sudo deploy/accesso-remoto.sh ddns NOME.ddns.net          # modalità A
sudo deploy/accesso-remoto.sh cloudflare registro.tuodominio.it   # modalità B
sudo deploy/accesso-remoto.sh lan                         # solo rete locale (come prima)
```

La scelta resta salvata in `/etc/registro-anomalie/accesso.env`: `install.sh` (anche dopo un
`git pull`) la riapplica da solo. In tutte le modalità la rete locale continua a funzionare.

> Prima di esporre l'app: installa gli aggiornamenti automatici di sicurezza
> (`sudo apt install -y unattended-upgrades`) e assicurati che tutti gli utenti abbiano password
> robuste (minimo 12 caratteri, già imposto dall'app).

---

## A. DDNS (fase di test)

Un nome gratuito tipo `registro-tuaazienda.ddns.net` punta all'IP pubblico dell'ufficio; il router
inoltra la porta 443 al Pi; Caddy ottiene da solo il certificato Let's Encrypt.

### A1. Controlla di avere un IP pubblico vero (passaggio manuale, 2 minuti)

1. Entra nella pagina del router e cerca l'**indirizzo IP WAN / Internet** (es. in *Stato*).
2. Da un PC dell'ufficio apri <https://api.ipify.org>.
3. Se i due numeri **coincidono**: ok, vai avanti.
   Se sono **diversi**, oppure l'IP WAN inizia con `100.64`–`100.127`, `10.`, `192.168.` o `172.16`–`172.31`,
   sei dietro **CGNAT**: da Internet non si può entrare. Chiedi all'operatore un IP pubblico (spesso
   gratuito o pochi euro al mese) oppure passa direttamente alla modalità B, che funziona comunque.

### A2. Crea il nome DDNS (passaggio manuale)

Scegli **uno** dei due servizi:

- **No-IP** (nomi `*.ddns.net`): registrati su <https://www.noip.com>, *Dynamic DNS* → *Create Hostname*,
  scegli il nome e il dominio `ddns.net`, tipo *A*. Con il piano gratuito No-IP manda un'email ogni
  30 giorni: va **confermata** con un clic, altrimenti il nome viene sospeso.
  Consigliato: crea una **DDNS Key** (*Dynamic DNS* → *DDNS Keys*) da usare al posto della password dell'account.
- **DuckDNS** (nomi `*.duckdns.org`): accedi su <https://www.duckdns.org>, aggiungi un sottodominio e
  copia il **token**. Nessuna conferma periodica.

### A3. Tieni aggiornato l'IP (passaggio manuale, una delle due strade)

- **Strada 1, consigliata: nel router.** Quasi tutti i router (FRITZ!Box: *Internet → Condivisioni →
  DynDNS*; TIM, Vodafone, TP-Link, ecc.: menu *DDNS* o *DNS dinamico*) aggiornano No-IP da soli.
  Inserisci nome, utente e password (o DDNS Key).
- **Strada 2: dal Pi** (se il router non lo supporta), *dopo* il punto A5:
  ```bash
  sudo deploy/accesso-remoto.sh ddns-client noip      # chiede utente e password (non restano nella cronologia)
  sudo deploy/accesso-remoto.sh ddns-client duckdns   # chiede il token
  ```
  Ogni 5 minuti il Pi controlla l'IP e aggiorna il nome solo se è cambiato.
  Log: `journalctl -u registro-ddns -n 20`. Per spegnerlo: `sudo deploy/accesso-remoto.sh ddns-client nessuno`.

### A4. Inoltro delle porte sul router (passaggio manuale)

Nella sezione *Port forwarding* / *Inoltro porte* / *Virtual server* / *NAT* del router:

| Porta esterna | Protocollo | Verso | Porta interna | Quando |
|---|---|---|---|---|
| 443 | TCP | IP fisso del Pi (es. 192.168.1.50) | 443 | sempre |
| 80 | TCP | IP fisso del Pi | 80 | solo con il filtro per paese (predefinito) |

- Il Pi deve avere un **IP fisso** (prenotazione DHCP sul router, vedi `deploy/README.md`).
- Se il router usa già la 443 o la 80 per la propria **gestione remota**, disattivala.
- **Non inoltrare mai** la 22 (SSH), la 8000 o la 8080. Disattiva l'**UPnP** del router.

### A5. Attiva la modalità sul Pi

```bash
sudo deploy/accesso-remoto.sh ddns registro-tuaazienda.ddns.net --email tua@email.it
```

- `--email` (facoltativa) riceve gli avvisi di Let's Encrypt (`--no-email` per toglierla).
- Il **filtro per paese** è acceso per l'Italia: da Internet la porta 443 risponde solo a IP italiani
  (la rete locale è sempre ammessa). Altri paesi: `--geo IT,SM`. Per spegnerlo: `--no-geo`
  (allora basta la sola porta 443 sul router e la 80 si può chiudere).
- Il certificato arriva in meno di un minuto: `journalctl -u caddy -f` (cerca *certificate obtained*).

### A6. Prova

Da un telefono con il **Wi-Fi spento** (rete 4G/5G) apri `https://registro-tuaazienda.ddns.net`:
deve comparire la pagina di login con il lucchetto, senza avvisi. Sui PC delle sedi non serve
installare nessun certificato. In ufficio si continua a usare `https://registro.local`
(il nome pubblico funziona anche dall'interno solo se il router supporta il *NAT loopback*).

Controlla che l'app veda gli IP veri: dopo un tentativo di accesso **sbagliato** da 4G,
`journalctl -u registro-anomalie -g "login fallito" -n 3` deve mostrare l'IP pubblico del telefono,
non quello del router. Se compare sempre l'IP del router, il router riscrive gli indirizzi: in quel
caso fail2ban e il limite per IP non possono distinguere i client, segnalalo.

### Protezioni attive in modalità DDNS

- **HTTPS** con certificato pubblico e HSTS; solo la porta 443 (più la 80 per Let's Encrypt, che
  risponde solo con il reindirizzamento all'HTTPS).
- **Limite ai tentativi** nell'app: 5 accessi falliti in 15 minuti per utente e per IP, poi attesa.
- **fail2ban**: dopo 10 tentativi falliti in 15 minuti l'IP viene bloccato nel firewall per 1 ora
  (di più se ci riprova, fino a 1 settimana). La rete locale non viene mai bloccata.
- **Filtro per paese** (nftables) con elenchi IP aggiornati ogni domenica.
- **Cookie** `__Host-` Secure, HttpOnly, SameSite=Strict; **CSRF** e controllo dell'origine.
- Schema delle API (`/api/openapi.json`) non pubblicato su Internet.

Comandi utili:

| Cosa | Comando |
|---|---|
| Riepilogo | `sudo deploy/accesso-remoto.sh stato` |
| IP bloccati | `sudo fail2ban-client status registro-login` |
| Sbloccare un IP | `sudo fail2ban-client set registro-login unbanip 1.2.3.4` |
| Filtro per paese | `sudo deploy/geo-filtro.sh stato` |
| Aggiornare subito gli elenchi | `sudo systemctl start registro-geo-aggiorna` |
| Accessi falliti | `journalctl -u registro-anomalie -g "login fallito"` |

Gli elenchi per paese si scaricano da ipdeny.com; se il download non riesce resta in uso l'ultimo
elenco salvato. Un utente che lavora dall'estero (o con una VPN estera) non entra: usa `--no-geo`
oppure la modalità B.

---

## B. Cloudflare Tunnel + Cloudflare Access (produzione)

Il Pi apre una connessione **in uscita** verso Cloudflare: il router non ha porte aperte e
l'indirizzo dell'ufficio non compare su Internet. Prima della pagina dell'app, Cloudflare Access
chiede l'email e manda un codice: solo gli indirizzi autorizzati arrivano al login del Registro.

### B1. Dominio su Cloudflare (passaggi manuali)

1. Crea un account gratuito su <https://dash.cloudflare.com>.
2. Compra un dominio (es. `tuaazienda-registro.it`, ~10-12 €/anno) da Cloudflare Registrar o da un
   altro registrar.
3. *Add a domain* → piano **Free**. Se il dominio è presso un altro registrar, Cloudflare indica due
   **nameserver**: sostituiscili nel pannello del registrar. L'attivazione richiede da pochi minuti a 24 ore.
4. In *SSL/TLS → Edge Certificates*: **Always Use HTTPS** attivo,
   *Minimum TLS Version* 1.2. In *Speed*: **Rocket Loader spento** (altera gli script e rompe l'app).

### B2. Zero Trust e tunnel (passaggi manuali)

1. Dal pannello apri **Zero Trust**, scegli il nome del team (es. `tuaazienda`) e il piano **Free**
   (fino a 50 utenti; può essere richiesta una carta anche per il piano a 0 €).
2. *Networks → Tunnels → Create a tunnel* → tipo **Cloudflared** → nome `registro`.
3. Nella pagina *Install and run a connector* **copia il comando** mostrato (contiene il token).
   **Non** lanciarlo: lo script del punto B3 installa cloudflared in modo più sicuro.
4. Vai avanti fino a *Public hostname* (o *Published application routes*) e aggiungi:
   - Subdomain: `registro` · Domain: il tuo dominio
   - Service: **HTTP** · URL: **`127.0.0.1:8080`**

### B3. Attiva la modalità sul Pi

```bash
sudo deploy/accesso-remoto.sh cloudflare registro.tuaazienda-registro.it
```

Lo script installa cloudflared dal repository ufficiale Cloudflare e chiede il token: incolla il
comando copiato al punto B2 (tiene solo il token). Il token resta in `/etc/cloudflared/registro.token`
(leggibile solo da root) e cloudflared gira come utente senza privilegi con un tetto di memoria.
Per cambiare token: `sudo NUOVO_TOKEN=1 deploy/accesso-remoto.sh cloudflare registro.tuaazienda-registro.it`.

Nel pannello il tunnel deve risultare **Healthy**.

### B4. Cloudflare Access: chi può entrare (passaggi manuali)

1. Zero Trust → *Access → Applications → Add an application* → **Self-hosted**.
2. Nome `Registro Anomalie`; dominio `registro.tuaazienda-registro.it`; *Session duration* `24 hours`.
3. Policy: nome `Utenti registro`, azione **Allow**, regola *Include → Emails*: l'elenco delle email
   degli operatori e dell'amministratore (oppure *Emails ending in* `@tuaazienda.it`).
4. Metodo di accesso: **One-time PIN** (codice via email, già attivo di default).
5. Salva e, nella scheda *Overview* dell'applicazione, copia l'**Application Audience (AUD) Tag**.
6. Torna al tunnel → *Public hostname* `registro…` → *Edit* → *Additional application settings →
   Access* → attiva **Protect with Access**, inserisci il nome del team e l'AUD Tag. Così anche il
   Pi rifiuta ogni richiesta che non sia passata da Access.

Ogni utente fa quindi due accessi: il codice via email di Cloudflare (una volta al giorno) e poi
utente e password del Registro. Per aggiungere o togliere una persona basta modificare la policy.

### B5. Router e prova

- Sul router **chiudi** gli inoltri delle porte 443 e 80 aperti per il DDNS e, se l'avevi attivato,
  spegni l'aggiornamento dal Pi: `sudo deploy/accesso-remoto.sh ddns-client nessuno`.
- Da un telefono in 4G apri `https://registro.tuaazienda-registro.it`: prima la pagina Cloudflare
  (email e codice), poi il login del Registro.

---

## Tornare indietro o cambiare modalità

| Da → a | Comando | Sul router |
|---|---|---|
| qualsiasi → DDNS | `sudo deploy/accesso-remoto.sh ddns NOME.ddns.net` | apri 443 (e 80 con il filtro) |
| qualsiasi → Cloudflare | `sudo deploy/accesso-remoto.sh cloudflare registro.dominio.it` | chiudi 443 e 80 |
| qualsiasi → solo rete locale | `sudo deploy/accesso-remoto.sh lan` | chiudi 443 e 80 |

Lo script prima controlla tutto (configurazione di Caddy, cloudflared e token del tunnel): se
qualcosa non va si ferma senza aver cambiato nulla. Poi spegne i servizi della modalità precedente
(tunnel, fail2ban, filtro per paese, aggiornamento DDNS) e accende quelli nuovi. Tornando al DDNS,
filtro per paese, email e aggiornamento dal Pi riprendono come erano stati impostati.
La configurazione precedente di Caddy resta in `/etc/caddy/Caddyfile.precedente`.

## Memoria del Raspberry Pi

| Componente | RAM tipica | Tetto impostato |
|---|---|---|
| Applicazione (FastAPI) | ~100 MB | 600 MB |
| Caddy | ~30-50 MB | — |
| fail2ban (solo DDNS) | ~40-60 MB | 200 MB |
| cloudflared (solo Cloudflare) | ~30-60 MB | 256 MB |
| Filtro per paese, aggiornamento DDNS | pochi MB, solo mentre girano | 128 / 64 MB |

Con 2 GB di RAM resta ampio margine in entrambe le modalità. Controllo: `free -h` e
`systemctl show registro-cloudflared -p MemoryCurrent` (o `fail2ban`).

## Se qualcosa non va

| Sintomo | Controllo |
|---|---|
| Dal 4G la pagina non si apre (DDNS) | `nslookup NOME.ddns.net` deve dare l'IP del punto A1; inoltro 443 sul router; `sudo deploy/geo-filtro.sh stato`; il telefono è in Italia? |
| Avviso di certificato (DDNS) | `journalctl -u caddy -n 50`: Let's Encrypt deve raggiungere la 443 (o la 80 con il filtro) da Internet |
| «Origine della richiesta non consentita» | il nome nel browser deve essere quello passato allo script; rilancia lo script con il nome giusto |
| Login sempre «troppi tentativi» | `sudo fail2ban-client status registro-login`, sblocca l'IP; l'app sblocca da sola dopo 15 minuti |
| Tunnel non *Healthy* | `journalctl -u registro-cloudflared -n 50`; token corretto? il Pi esce su Internet? |
| Pagina Cloudflare «Bad gateway» | il Public hostname deve puntare a `HTTP` `127.0.0.1:8080`; `systemctl status caddy` |
