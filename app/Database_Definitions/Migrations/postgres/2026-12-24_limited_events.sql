-- Draft and sealed events (Tududi 52, app/API/handlers/tournaments.py): an event's type and set, and
-- the decks an event makes for its players when it starts.
ALTER TABLE Tournaments
    ADD COLUMN LimitedType varchar(10),  -- 'Booster' or 'Sealed'; NULL for any other event
    ADD COLUMN SetCode varchar(10),
    ADD CONSTRAINT ck_tournaments_limited CHECK (
        (LimitedType IS NULL AND SetCode IS NULL) OR (LimitedType IN ('Booster', 'Sealed') AND SetCode IS NOT NULL));

ALTER TABLE Decks
    ADD COLUMN TournamentID integer,     -- the event that made this deck; NULL for a player's own
    ADD COLUMN CentralName varchar(255), -- what Central is sent instead of Name; NULL sends Name
    ADD CONSTRAINT fk_decks_tournaments FOREIGN KEY (TournamentID) REFERENCES Tournaments (TournamentID);

CREATE INDEX ix_decks_tournamentid ON Decks (TournamentID) WHERE TournamentID IS NOT NULL;

-- The 1v1 Limited format, on the layout the store's other two-player formats use (Standard's first).
-- A store with no two-player format gets nothing: on a new database this would take GameFormatID 1,
-- which is Commander's.
INSERT INTO GameFormats (GameFormatName, GameFormatCode, RulesDescription, CommanderDamage, Active, CreateDate, CreatorID,
                         UpdateDate, UpdatorID, LayoutKey, PlayerCount, StartingLife, HasPoisonCounters, MaxPoisonCounters,
                         HasTeams, SharedTeamResources, GameLayoutID)
SELECT 'Limited', 'LIM', 'Draft or sealed: 40 card deck from the cards you open, 20 life, 10 poison counters', false, 1,
       CURRENT_TIMESTAMP, 'MTG-Stats-Migration', CURRENT_TIMESTAMP, 'MTG-Stats-Migration', f.LayoutKey, 2, 20, true, 10,
       false, false, f.GameLayoutID
FROM GameFormats f
WHERE f.PlayerCount = 2 AND NOT f.HasTeams
  AND NOT EXISTS (SELECT 1 FROM GameFormats x WHERE x.GameFormatCode = 'LIM' OR LOWER(x.GameFormatName) = 'limited')
ORDER BY CASE WHEN f.GameFormatCode = 'STD' THEN 0 ELSE 1 END, f.GameFormatID
LIMIT 1;
