-- Scansioni del documento annotato (campo «Allegato PTF»): già compresse in JPEG, una riga
-- per pagina. Un allegato può essere condiviso da più righe dello stesso documento.
CREATE TABLE allegati (
    id               INTEGER PRIMARY KEY,
    created_by       INTEGER NOT NULL REFERENCES users(id),
    created_at       TEXT    NOT NULL,
    nome             TEXT    NOT NULL CHECK (length(nome) BETWEEN 1 AND 120),
    tipo             TEXT    NOT NULL CHECK (tipo IN ('jpeg', 'png', 'pdf', 'heic', 'webp')),
    bytes_originale  INTEGER NOT NULL CHECK (bytes_originale > 0),
    bytes_salvati    INTEGER NOT NULL CHECK (bytes_salvati > 0),
    pagine           INTEGER NOT NULL CHECK (pagine BETWEEN 1 AND 20),
    sha256           TEXT    NOT NULL
);
CREATE INDEX idx_allegati_created ON allegati(created_by, created_at);

CREATE TABLE allegati_pagine (
    allegato_id INTEGER NOT NULL REFERENCES allegati(id) ON DELETE CASCADE,
    n           INTEGER NOT NULL CHECK (n >= 1),
    larghezza   INTEGER NOT NULL,
    altezza     INTEGER NOT NULL,
    colore      INTEGER NOT NULL CHECK (colore IN (0, 1)),
    jpeg        BLOB    NOT NULL,
    PRIMARY KEY (allegato_id, n)
);

ALTER TABLE anomalie ADD COLUMN allegato_id INTEGER REFERENCES allegati(id);
CREATE INDEX idx_anomalie_allegato ON anomalie(allegato_id);

-- Scansione del documento di rivendita (colonna AA «allegati»): un file distinto da quello
-- del cliente di origine.
ALTER TABLE anomalie ADD COLUMN r_allegato_id INTEGER REFERENCES allegati(id);
CREATE INDEX idx_anomalie_r_allegato ON anomalie(r_allegato_id);

-- Abilitazioni per utente, decise dall'amministratore:
-- scansioni = può caricare le scansioni nelle righe;
-- scansioni_file_unico = (in studio) un solo file con tutti i documenti, abbinati alle righe con OCR.
ALTER TABLE users ADD COLUMN scansioni INTEGER NOT NULL DEFAULT 1 CHECK (scansioni IN (0, 1));
ALTER TABLE users ADD COLUMN scansioni_file_unico INTEGER NOT NULL DEFAULT 0 CHECK (scansioni_file_unico IN (0, 1));
