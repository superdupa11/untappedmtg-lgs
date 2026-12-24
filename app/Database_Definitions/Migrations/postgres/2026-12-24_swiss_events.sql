-- Swiss events (Tududi 499, app/API/handlers/tournaments.py): how an event pairs its first stage, its
-- number of rounds, who dropped out, and the points each side had when a Swiss match was paired.
-- PlayoffSize can now be 0, for no playoff. Existing events are round robins.
ALTER TABLE Tournaments
    ADD COLUMN Pairing varchar(12) NOT NULL DEFAULT 'RoundRobin',
    ADD COLUMN RoundCount smallint,           -- Swiss only; NULL until the start means "from the entrant count"
    ADD CONSTRAINT ck_tournaments_pairing CHECK (
        (Pairing = 'RoundRobin' AND RoundCount IS NULL) OR (Pairing = 'Swiss' AND (RoundCount IS NULL OR RoundCount > 0)));

ALTER TABLE TournamentEntrants
    ADD COLUMN DroppedAfterRound smallint;    -- the last round they finished; NULL while they're playing

ALTER TABLE TournamentMatches
    ADD COLUMN Entrant1Points smallint,       -- each side's points when a Swiss round was paired
    ADD COLUMN Entrant2Points smallint;
