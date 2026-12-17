-- Prezzo della rivendita «listino» (Y): l'operatore può scrivere «listino» al posto
-- dell'importo quando non lo conosce. La riga si salva ma non si può validare né inviare
-- finché il validatore non scrive un prezzo numerico.
-- Le righe esistenti hanno tutte un prezzo numerico o nessuna rivendita: restano a 0.
ALTER TABLE anomalie ADD COLUMN r_prezzo_listino INTEGER NOT NULL DEFAULT 0
    CHECK (r_prezzo_listino IN (0, 1));

-- Difesa in profondità: «listino» esclude un importo, e una riga «listino» non può
-- diventare validata o inviata (né nascere così).
CREATE TRIGGER anomalie_listino_ins BEFORE INSERT ON anomalie
WHEN NEW.r_prezzo_listino = 1 AND (NEW.r_prezzo_cent IS NOT NULL OR NEW.status IN ('validata', 'inviata'))
BEGIN
    SELECT RAISE(ABORT, 'prezzo listino: riga non validabile');
END;

CREATE TRIGGER anomalie_listino_upd BEFORE UPDATE ON anomalie
WHEN NEW.r_prezzo_listino = 1 AND (NEW.r_prezzo_cent IS NOT NULL OR NEW.status IN ('validata', 'inviata'))
BEGIN
    SELECT RAISE(ABORT, 'prezzo listino: riga non validabile');
END;
