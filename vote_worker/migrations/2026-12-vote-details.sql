-- Run once on a database made before 26 December 2026, before deploying the new server. Old votes stay as they are.
ALTER TABLE votes ADD COLUMN side TEXT;
ALTER TABLE votes ADD COLUMN ms INTEGER;
ALTER TABLE votes ADD COLUMN source TEXT;
ALTER TABLE votes ADD COLUMN room TEXT;
ALTER TABLE votes ADD COLUMN lead INTEGER;
