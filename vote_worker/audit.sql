-- Read only. Are votes from the game (source = game) as good as the others (source = pairs)?
-- 1. Is one side clicked more than the other? Expected: about half A in both.
SELECT source, COUNT(*) AS votes, ROUND(AVG(side = 'A'), 2) AS share_a, ROUND(AVG(ms) / 1000.0, 1) AS seconds FROM votes WHERE source IS NOT NULL GROUP BY source;
-- 2. Does the color of the room win? Expected: about the same for every room.
SELECT room, COUNT(*) AS wins FROM votes WHERE source = 'game' GROUP BY room;
-- 3. Do players vote for the hands they scored more with? Expected: about half.
SELECT COUNT(*) AS votes, ROUND(AVG(lead > 0), 2) AS share_better_score FROM votes WHERE source = 'game' AND lead <> 0;
-- 4. The same pairs judged both ways: wins of the first configuration of the pair.
SELECT round, duel, MIN(winner, loser) AS configuration,
       SUM(source = 'game') AS game_votes, SUM(source = 'game' AND winner < loser) AS game_wins,
       SUM(source IS NOT 'game') AS other_votes, SUM(source IS NOT 'game' AND winner < loser) AS other_wins
FROM votes GROUP BY round, duel HAVING game_votes > 0 AND other_votes > 0 ORDER BY game_votes DESC;
