-- Fase 3: il PDF esattamente come è stato inviato (per riaprirlo e rimandarlo identico)
-- e gli eventuali destinatari rifiutati dal server SMTP.
ALTER TABLE invii ADD COLUMN pdf BLOB;
ALTER TABLE invii ADD COLUMN rifiutati TEXT;
