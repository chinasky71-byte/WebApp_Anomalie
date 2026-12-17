# Installazione sul Raspberry Pi (Fase 4)

Un solo Raspberry Pi 4 (2–4 GB) con **Raspberry Pi OS Lite 64 bit (Bookworm)** basta per 3 operatori
e 1 amministratore. Componenti: il servizio `registro-anomalie` (FastAPI, ~100 MB di RAM, solo su
127.0.0.1), **Caddy** per l'HTTPS, un **backup giornaliero** cifrato. Nessun database server, nessun container.

## 1. Preparare il Raspberry Pi

1. Con *Raspberry Pi Imager* scrivi **Raspberry Pi OS Lite (64-bit)** sulla scheda SD (o meglio su un SSD USB).
   Nelle impostazioni dell'Imager: nome host `registro`, utente e password, SSH attivo, fuso orario Europe/Rome.
2. Avvia il Pi collegato alla rete dell'ufficio e dal router assegnagli un **indirizzo IP fisso**.
3. Collegati: `ssh utente@registro.local` e aggiorna: `sudo apt update && sudo apt full-upgrade -y`.

## 2. Installare

```bash
sudo apt install -y git
sudo git clone https://github.com/chinasky71-byte/webapp_anomalie /opt/registro-anomalie
sudo /opt/registro-anomalie/deploy/install.sh registro.local
sudo registro-cli create-admin admin --display-name "Nome Cognome"
```

`install.sh` crea l'utente di servizio `registro`, la **chiave del database** in
`/etc/registro-anomalie/db.key` (solo la prima volta), l'ambiente Python, applica le migrazioni,
installa i servizi systemd e configura Caddy per `https://registro.local` (più l'eventuale accesso
da Internet già scelto, vedi [ACCESSO-REMOTO.md](ACCESSO-REMOTO.md)).

> **La chiave è tutto.** Senza `/etc/registro-anomalie/db.key` il database e i backup sono illeggibili.
> Subito dopo l'installazione copiala su una chiavetta USB da custodire **lontano dal Pi**:
> `sudo cp /etc/registro-anomalie/db.key /media/<chiavetta>/registro-db.key`

Il primo amministratore entra su `https://registro.local`, poi da **Amministrazione** crea gli
operatori (con password provvisoria, da cambiare al primo accesso) e configura l'**email SMTP**.

## 3. HTTPS in rete locale

Caddy emette da solo un certificato per `registro.local` con una propria autorità (CA) interna.
Perché i browser non mostrino l'avviso, su ogni PC dell'ufficio va installato **una volta** il
certificato radice:

```bash
sudo install -m 0644 /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt /tmp/registro-ca.crt
# poi copialo sul PC (es. con una chiavetta o: scp utente@registro.local:/tmp/registro-ca.crt .)
```

- **Windows**: doppio clic su `registro-ca.crt` → *Installa certificato* → *Computer locale* →
  *Autorità di certificazione radice attendibili*.
- **macOS**: doppio clic → Portachiavi *Sistema* → apri il certificato → *Fidati sempre*.

Se i PC non risolvono `registro.local`, usa l'IP fisso: `sudo /opt/registro-anomalie/deploy/install.sh 192.168.1.50`.
`/etc/caddy/Caddyfile` è generato da `deploy/accesso-remoto.sh`: non modificarlo a mano.

## 3 bis. Accesso dalle sedi distaccate (Internet)

Due modalità pronte, selezionabili con un comando: **DDNS** con Let's Encrypt per la fase di test,
**Cloudflare Tunnel + Access** per la produzione. Guida passo passo, compresi i passaggi su router
e DNS: [ACCESSO-REMOTO.md](ACCESSO-REMOTO.md).

## 4. Backup e ripristino

- Ogni notte alle 02:30 (`registro-backup.timer`) viene creata in `/var/lib/registro-anomalie/backup`
  una copia **cifrata con la stessa chiave** e **verificata** (`integrity_check`); se ne tengono 30.
- Seconda copia su chiavetta USB (consigliata). Pi OS Lite non monta le chiavette da solo:
  1. inserisci la chiavetta e trova il suo UUID con `lsblk -f` (es. `sda1  vfat  ...  1A2B-3C4D`);
  2. `sudo mkdir -p /media/backup` e aggiungi a `/etc/fstab` la riga
     `UUID=1A2B-3C4D /media/backup vfat nofail,x-systemd.device-timeout=5,uid=registro,gid=registro,umask=077 0 0`;
  3. `sudo systemctl daemon-reload && sudo mount /media/backup`;
  4. crea `/etc/registro-anomalie/backup.env` con `REGISTRO_BACKUP_COPY_DIR=/media/backup`.

  Se la chiavetta manca, il backup locale si fa comunque e il log lo segnala. Ogni copia viene
  verificata prima di sostituire quelle vecchie.
- Copiare la chiave a mano su una chiavetta: `lsblk -f` per trovarla, `sudo mount /dev/sda1 /mnt`,
  `sudo cp /etc/registro-anomalie/db.key /mnt/registro-db.key`, `sync`, `sudo umount /mnt`.
- Backup manuale: `sudo systemctl start registro-backup` · stato: `systemctl list-timers registro-backup`
  · esito: `journalctl -u registro-backup -n 20`.
- Verifica di una copia (percorso assoluto): `sudo registro-cli check /var/lib/registro-anomalie/backup/registro-AAAAMMGG-hhmmss.db`

**Ripristino** (es. dopo la rottura della scheda SD). L'ordine conta: la chiave vecchia va rimessa
**prima** di `install.sh`, altrimenti ne verrebbe creata una nuova che non apre i backup.
Non sovrascrivere mai la chiave conservata sulla chiavetta.

```bash
# 1. sistema pulito + clone come al punto 2 (senza lanciare ancora install.sh), poi:
sudo mkdir -p /etc/registro-anomalie
sudo install -m 0400 /media/<chiavetta>/registro-db.key /etc/registro-anomalie/db.key
# (se li avevi, rimetti anche /etc/registro-anomalie/backup.env e registro.env)
# 2. installa: trova la chiave esistente e la usa
sudo /opt/registro-anomalie/deploy/install.sh registro.local
# 3. rimetti il database dal backup
sudo systemctl stop registro-anomalie
sudo rm -f /var/lib/registro-anomalie/registro.db-wal /var/lib/registro-anomalie/registro.db-shm
sudo install -m 0600 -o registro -g registro /percorso/assoluto/copia.db /var/lib/registro-anomalie/registro.db
sudo registro-cli check /var/lib/registro-anomalie/registro.db
sudo registro-cli migrate
sudo systemctl start registro-anomalie
```

Su un sistema nuovo Caddy crea una **nuova CA**: reinstalla `registro-ca.crt` sui PC (punto 3).
Per via di HSTS il browser non permette di ignorare l'avviso finché il nuovo certificato non è installato.

## 5. Aggiornare

```bash
cd /opt/registro-anomalie && sudo git pull && sudo deploy/install.sh registro.local
```

Le migrazioni del database si applicano da sole; chiave, dati e impostazioni restano.

## 6. Controlli utili

| Cosa | Comando |
|---|---|
| Stato del servizio | `systemctl status registro-anomalie` |
| Log dell'applicazione | `journalctl -u registro-anomalie -f` |
| Log degli accessi HTTPS | `sudo tail -f /var/log/caddy/registro.log` |
| Memoria usata | `systemctl show registro-anomalie -p MemoryCurrent` |
| Riavvio | `sudo systemctl restart registro-anomalie` |

## Sicurezza in breve

- Dati su disco cifrati (SQLCipher AES-256); chiave leggibile solo dall'utente `registro`.
- Il servizio gira come utente senza privilegi, con filesystem in sola lettura tranne la cartella dati,
  senza capability, con un tetto di memoria (600 MB) e riavvio automatico.
- Il backend ascolta solo su 127.0.0.1: dalla rete si passa solo da Caddy (HTTPS, HSTS, limite 2 MB
  per richiesta). Cookie `__Host-` Secure/HttpOnly/SameSite=Strict, CSRF, limite ai tentativi di login,
  password Argon2id, CSP rigida.
- Consigliato: `sudo apt install unattended-upgrades` per gli aggiornamenti di sicurezza automatici e un
  firewall che lasci aperte solo le porte 80 e 443, e SSH solo dalla rete locale:
  `sudo apt install ufw && sudo ufw allow 80,443/tcp && sudo ufw allow from 192.168.0.0/16 to any port 22 proto tcp && sudo ufw enable`
  e, perché i PC trovino `registro.local`, `sudo ufw allow from 192.168.0.0/16 to any port 5353 proto udp`
  (adatta `192.168.0.0/16` alla rete dell'ufficio; con la modalità Cloudflare la 80 e la 443 servono solo alla rete locale).
- Accesso da Internet: protezioni aggiuntive (fail2ban, filtro per paese, Cloudflare Access) in [ACCESSO-REMOTO.md](ACCESSO-REMOTO.md).
