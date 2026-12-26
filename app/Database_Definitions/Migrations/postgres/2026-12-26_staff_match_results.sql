-- A match result staff set by hand (app/API/handlers/tournaments.py, set_result), for a wrong or missing
-- entry: each side's game wins. It replaces the result from the match's games. NULL means the games decide.
ALTER TABLE TournamentMatches
    ADD COLUMN StaffEntrant1Wins smallint,
    ADD COLUMN StaffEntrant2Wins smallint,
    ADD CONSTRAINT ck_tournamentmatches_staffwins CHECK (
        (StaffEntrant1Wins IS NULL AND StaffEntrant2Wins IS NULL) OR (StaffEntrant1Wins >= 0 AND StaffEntrant2Wins >= 0));
