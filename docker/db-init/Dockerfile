# psql runner that sets up and migrates the LGS's Postgres (init.sh), and takes the nightly dumps
# (backup.sh). Built on the same image as the `db` service, so the client tools match the server
# and the host has nothing extra to pull. Keep the tag in step with docker-compose.yml.
FROM postgres:18.6-trixie

WORKDIR /schema
COPY app/Database_Definitions/postgres ./postgres
COPY app/Database_Definitions/Migrations/postgres ./Migrations/postgres
COPY docker/db-init/init.sh docker/db-init/backup.sh ./
RUN chmod +x ./init.sh ./backup.sh

ENTRYPOINT ["./init.sh"]
