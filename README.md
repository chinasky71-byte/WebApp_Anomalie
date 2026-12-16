# WebApp_Anomalie

Registro Anomalie: webapp per l'inserimento, la validazione e l'invio delle anomalie del
foglio «Registro Protocollo», pensata per girare su un Raspberry Pi 4.

- [`backend/`](backend/README.md): API FastAPI con database SQLCipher cifrato (Fase 1).
- [`frontend/`](frontend/README.md): griglia di inserimento stile Excel, JS puro senza build (Fase 2).
- [`deploy/`](deploy/README.md): installazione sul Raspberry Pi (systemd, Caddy HTTPS, backup) (Fase 4).
