"""The writes and reports the stored procedures used to run before the move to Postgres
(docs/postgres_migration.md, Phase 2). Each function names the procedure it replaced; their SQL is
in the git history at fa2d43e, app/Database_Definitions/Stored_Procs/. Values are bound as parameters, never built into the
query text, so text outside Windows-1252 is stored as typed instead of as '?'."""
