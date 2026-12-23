-- Raw votes; voter is a daily hash and is erased after a day.
CREATE TABLE IF NOT EXISTS votes (
  id INTEGER PRIMARY KEY,
  round TEXT NOT NULL,
  duel TEXT NOT NULL,
  winner TEXT NOT NULL,
  loser TEXT NOT NULL,
  voter TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS votes_by_voter ON votes (voter, round, duel);

-- Running totals, so showing results never has to read every vote.
CREATE TABLE IF NOT EXISTS tallies (
  round TEXT NOT NULL,
  duel TEXT NOT NULL,
  winner TEXT NOT NULL,
  loser TEXT NOT NULL,
  n INTEGER NOT NULL,
  PRIMARY KEY (round, duel, winner)
);

CREATE TRIGGER IF NOT EXISTS count_vote AFTER INSERT ON votes
BEGIN
  INSERT INTO tallies (round, duel, winner, loser, n) VALUES (NEW.round, NEW.duel, NEW.winner, NEW.loser, 1)
  ON CONFLICT (round, duel, winner) DO UPDATE SET n = n + 1;
END;
