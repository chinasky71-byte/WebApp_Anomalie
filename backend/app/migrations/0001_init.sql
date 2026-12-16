-- Registro Anomalie: schema iniziale (Fase 1)
-- Convenzioni: timestamp TEXT ISO 8601 UTC; quantità in millesimi (INTEGER),
-- importi in centesimi, percentuali in punti base (1% = 100). Nessuna cancellazione fisica
-- delle righe del registro.

CREATE TABLE users (
    id                   INTEGER PRIMARY KEY,
    username             TEXT    NOT NULL UNIQUE COLLATE NOCASE
                         CHECK (length(username) BETWEEN 3 AND 40),
    password_hash        TEXT    NOT NULL,
    role                 TEXT    NOT NULL CHECK (role IN ('operatore', 'admin')),
    display_name         TEXT    NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
    active               INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    must_change_password INTEGER NOT NULL DEFAULT 1 CHECK (must_change_password IN (0, 1)),
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL,
    last_login_at        TEXT
);

CREATE TABLE causali (
    id                 INTEGER PRIMARY KEY,
    label              TEXT    NOT NULL UNIQUE COLLATE NOCASE
                       CHECK (length(label) BETWEEN 2 AND 60),
    -- none = nessun valore; eur = importo in euro; percent = percentuale di sconto
    value_kind         TEXT    NOT NULL DEFAULT 'none' CHECK (value_kind IN ('none', 'eur', 'percent')),
    -- 1 = con questa causale il blocco Rivendita è obbligatorio
    richiede_rivendita INTEGER NOT NULL DEFAULT 0 CHECK (richiede_rivendita IN (0, 1)),
    sort_order         INTEGER NOT NULL DEFAULT 0,
    active             INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at         TEXT    NOT NULL,
    updated_at         TEXT    NOT NULL
);

-- Anagrafica agenti: sarà caricata da import CSV in una fase successiva.
-- La colonna G «Agente» si valorizzerà cercando il Codice Cliente (codice punto vendita).
CREATE TABLE agenti (
    codice_punto_vendita TEXT PRIMARY KEY CHECK (length(codice_punto_vendita) BETWEEN 1 AND 20),
    sigla                TEXT NOT NULL CHECK (length(sigla) BETWEEN 1 AND 20),
    imported_at          TEXT NOT NULL
);

-- Un invio email a FILENI («Invio prog.»). Popolata in Fase 3.
CREATE TABLE invii (
    id              INTEGER PRIMARY KEY,
    anno            INTEGER NOT NULL,
    prog            INTEGER NOT NULL CHECK (prog > 0),
    data_invio      TEXT    NOT NULL,           -- colonna B (YYYY-MM-DD)
    settimana       INTEGER NOT NULL CHECK (settimana BETWEEN 1 AND 53),  -- colonna E (ISO)
    mese            INTEGER NOT NULL CHECK (mese BETWEEN 1 AND 12),       -- colonna F
    sent_by         INTEGER NOT NULL REFERENCES users(id),
    recipients      TEXT    NOT NULL,
    smtp_message_id TEXT,
    esito           TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    UNIQUE (anno, prog)
);

CREATE TABLE anomalie (
    id               INTEGER PRIMARY KEY,
    -- Tracciamento
    created_by       INTEGER NOT NULL REFERENCES users(id),
    created_at       TEXT    NOT NULL,
    updated_by       INTEGER NOT NULL REFERENCES users(id),
    updated_at       TEXT    NOT NULL,
    row_version      INTEGER NOT NULL DEFAULT 1,

    -- Stato: una riga entra nel registro solo completa, quindi parte da 'da_validare'
    status           TEXT    NOT NULL DEFAULT 'da_validare'
                     CHECK (status IN ('da_validare', 'da_correggere', 'validata', 'inviata')),
    correction_note  TEXT,
    validated_by     INTEGER REFERENCES users(id),
    validated_at     TEXT,

    -- Blocco Protocollo (A-G): valorizzato dal sistema
    invio_id         INTEGER REFERENCES invii(id),
    agente           TEXT,

    -- Blocco Anomalia / Cliente origine (K-R): obbligatori
    o_codice_cliente TEXT    NOT NULL CHECK (length(o_codice_cliente) BETWEEN 1 AND 10),
    o_denominazione  TEXT    NOT NULL CHECK (length(o_denominazione) BETWEEN 1 AND 80),
    o_documento      TEXT    NOT NULL CHECK (length(o_documento) BETWEEN 1 AND 12),
    o_data           TEXT    NOT NULL CHECK (date(o_data) IS o_data),
    causale_id       INTEGER NOT NULL REFERENCES causali(id),
    causale_value    INTEGER CHECK (causale_value IS NULL OR causale_value > 0),
    prodotto         TEXT    NOT NULL CHECK (length(prodotto) BETWEEN 1 AND 60),
    o_um             TEXT    NOT NULL CHECK (o_um IN ('cf', 'kg')),
    o_qta_milli      INTEGER NOT NULL CHECK (o_qta_milli > 0),
    o_allegato_n     INTEGER,

    -- Blocco Rivendita (T-AA): facoltativo
    r_codice_cliente TEXT    CHECK (r_codice_cliente IS NULL OR length(r_codice_cliente) BETWEEN 1 AND 10),
    r_denominazione  TEXT    CHECK (r_denominazione IS NULL OR length(r_denominazione) BETWEEN 1 AND 80),
    r_documento      TEXT    CHECK (r_documento IS NULL OR length(r_documento) BETWEEN 1 AND 30),
    r_data           TEXT    CHECK (r_data IS NULL OR date(r_data) IS r_data),
    r_um             TEXT    CHECK (r_um IS NULL OR r_um IN ('cf', 'kg')),
    r_qta_milli      INTEGER CHECK (r_qta_milli IS NULL OR r_qta_milli > 0),
    r_prezzo_cent    INTEGER CHECK (r_prezzo_cent IS NULL OR r_prezzo_cent > 0),
    r_sconto_bp      INTEGER CHECK (r_sconto_bp IS NULL OR r_sconto_bp BETWEEN 1 AND 10000),
    r_allegati_n     INTEGER,

    -- Blocco Note e DDT (AC-AE)
    altre_note       TEXT    CHECK (altre_note IS NULL OR length(altre_note) <= 200),
    ddt_rivendita_n  TEXT    CHECK (ddt_rivendita_n IS NULL OR length(ddt_rivendita_n) <= 30),
    ddt_firmato      TEXT    CHECK (ddt_firmato IS NULL OR ddt_firmato IN ('si', 'no')),

    -- Cancellazione logica
    deleted_at       TEXT,
    deleted_by       INTEGER REFERENCES users(id),

    -- Vincoli replicati dal server (difesa in profondità)
    CHECK (o_um <> 'cf' OR o_qta_milli % 1000 = 0),
    CHECK (r_um IS NOT 'cf' OR r_qta_milli IS NULL OR r_qta_milli % 1000 = 0),
    CHECK ((r_qta_milli IS NULL) = (r_um IS NULL)),
    CHECK ((status = 'inviata') = (invio_id IS NOT NULL)),
    CHECK (status <> 'validata' OR validated_by IS NOT NULL),
    CHECK (status <> 'da_correggere' OR correction_note IS NOT NULL)
);

CREATE INDEX idx_anomalie_status ON anomalie(status);
CREATE INDEX idx_anomalie_invio ON anomalie(invio_id);
CREATE INDEX idx_anomalie_created ON anomalie(created_by, created_at);

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE sessions (
    -- SHA-256 del token del cookie: il token in chiaro non è mai salvato
    id_hash     TEXT    PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    csrf_token  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL,
    last_seen   TEXT    NOT NULL,
    expires_at  TEXT    NOT NULL,
    ip          TEXT,
    user_agent  TEXT
);
CREATE INDEX idx_sessions_user ON sessions(user_id);

CREATE TABLE login_attempts (
    id       INTEGER PRIMARY KEY,
    username TEXT    NOT NULL COLLATE NOCASE,
    ip       TEXT    NOT NULL,
    at       TEXT    NOT NULL,
    success  INTEGER NOT NULL CHECK (success IN (0, 1))
);
CREATE INDEX idx_login_attempts_user ON login_attempts(username, at);
CREATE INDEX idx_login_attempts_ip ON login_attempts(ip, at);

CREATE TABLE audit_log (
    id        INTEGER PRIMARY KEY,
    at        TEXT    NOT NULL,
    user_id   INTEGER REFERENCES users(id),
    username  TEXT,
    action    TEXT    NOT NULL,
    entity    TEXT,
    entity_id INTEGER,
    before    TEXT,   -- JSON
    after     TEXT,   -- JSON
    ip        TEXT
);
CREATE INDEX idx_audit_entity ON audit_log(entity, entity_id);
CREATE INDEX idx_audit_at ON audit_log(at);

-- Audit log append-only: nessuna modifica né cancellazione
CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log è append-only'); END;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log è append-only'); END;

-- Le righe del registro non si cancellano fisicamente
CREATE TRIGGER anomalie_no_delete BEFORE DELETE ON anomalie
BEGIN SELECT RAISE(ABORT, 'anomalie: usare la cancellazione logica'); END;

-- Set iniziale di causali
INSERT INTO causali (label, value_kind, richiede_rivendita, sort_order, created_at, updated_at) VALUES
    ('Non ordinato',                         'none',    0,  10, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Richiesta rivendita ad altro cliente', 'none',    1,  20, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Reso/Distruzione (merce non idonea)',  'none',    0,  30, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Manca da sede',                        'none',    0,  40, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Peso riscontrato',                     'none',    0,  50, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Cliente / Negozio chiuso',             'none',    0,  60, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Cambio destinazione',                  'none',    0,  70, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Reso interno errato',                  'none',    0,  80, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Confezioni rotte',                     'none',    0,  90, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Prezzo €',                             'eur',     0, 100, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    ('Sconto %',                             'percent', 0, 110, strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now'));
